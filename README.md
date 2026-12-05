# SiloDrop

A secure multi-tenant document pipeline on AWS. Tenants upload files straight to a private S3 bucket, every file is scanned for malware with ClamAV, infected files are quarantined, and tenant A can never read or write tenant B's files.

"Multi-tenant" means many customers share one system. "Documents" is neutral sample data. Region: Mumbai (`ap-south-1`).

I run the stack only to test it and destroy it afterwards to avoid cost. The screenshots below are from live runs on 4 and 5 December 2026.

## How it works

```mermaid
flowchart LR
  C["Tenant client"] -->|"1. tenant_id and filename"| P["Presign Lambda"]
  P -->|"2. assume role with session policy"| T["Tenant upload role"]
  P -->|"3. 60 second presigned URL"| C
  C -->|"4. PUT file"| U[("Uploads bucket, private")]
  U -->|"5. S3 event"| Q["SQS queue"]
  Q --> S["Scanner Lambda, container with ClamAV"]
  Q -.->|"after 3 failed tries"| D["Dead-letter queue"]
  S -->|"CLEAN or INFECTED"| DB[("DynamoDB documents")]
  S -->|"infected file"| X[("Quarantine bucket")]
  S -->|"every outcome"| A[("DynamoDB audit log")]
  D --> AL["CloudWatch alarms"]
  X --> AL
  S --> AL
  AL --> N["SNS email"]
```

1. The client asks the presign Lambda for an upload URL, naming a tenant and a filename.
2. The Lambda validates both, then assumes the tenant upload role with a session policy that allows `s3:PutObject` on that one tenant's prefix only.
3. It signs a 60-second URL with those temporary credentials and returns it. The URL is never logged.
4. The client uploads directly to S3. The file never passes through my code.
5. S3 sends an event to SQS. A container Lambda running ClamAV scans the file and writes the status to DynamoDB.
6. Infected files go to a separate quarantine bucket, and every outcome writes an audit entry. Messages that fail three times land in a dead-letter queue (DLQ). Alarms email me through SNS.

## Security model

- **Tenant isolation is enforced by IAM, not only by code.** The role is the ceiling and the session policy narrows it per request. AWS applies the intersection on every S3 call, so even a buggy Lambda cannot produce a URL that writes outside the tenant's prefix.
- **The presign role has no S3 permission.** Its only power is assuming the tenant role. The tenant role trusts only the presign role.
- **Fail closed.** The scanner treats exit code 0 as clean and 1 as infected. Anything else raises, so a file that could not be scanned is retried and then lands in the DLQ. It is never marked CLEAN.
- **Write-only audit log.** The scanner role can add audit events but has no update, delete or read permission on that table.
- **No stored AWS keys in CI.** Deploys use GitHub OIDC. The trust policy only accepts workflows from this repository on `main`, matched on numeric owner and repo IDs.

More detail and the trade-offs I rejected are in [docs/design_decisions.md](docs/design_decisions.md).

## Results

| Measurement | Value |
|---|---|
| ClamAV signatures loaded | 3,628,228 |
| Scan time per file | about 14 s |
| Scanner peak memory | 1164 MB (configured 2048 MB) |
| Automated tests | 44 (20 scanner, 24 presign) |

**Cross-tenant proof** (`tests/cross_tenant_proof.py`, run against the deployed stack):

```
Live checks (deployed presign Lambda and real S3)
PASS  presign for tenant-a returns an upload URL
PASS  tenant-a URL uploads to tenant-a/proof.txt (got 200, expected 200)
PASS  same URL pointed at tenant-b/ is rejected (got 403, expected 403)
PASS  unknown tenant is rejected by the Lambda (got 400, expected 400)
PASS  path traversal filename is rejected by the Lambda (got 400, expected 400)
PASS  filename with a slash is rejected by the Lambda (got 400, expected 400)

IAM evaluation (policy simulator, not a live S3 call)
PASS  control: the role alone may PutObject to tenant-b (allowed)
PASS  tenant-a session may PutObject to tenant-a (allowed)
PASS  tenant-a session may NOT PutObject to tenant-b (implicitDeny)
PASS  tenant-a session may NOT read objects (implicitDeny)

10/10 checks passed
```

The IAM section is a simulation, not a live S3 call. The control line shows the role alone could write to tenant-b, so the session policy is what blocks it.

**Live pipeline run** (a clean file, then the standard EICAR test file):

| | |
|---|---|
| ![DynamoDB documents table with a CLEAN and an INFECTED item](docs/screenshots/dynamodb-documents.png) | ![Quarantine bucket holding the infected file](docs/screenshots/quarantine-bucket.png) |
| Status table: `hello.txt` CLEAN, `eicar.txt` INFECTED | Infected file in the quarantine bucket |
| ![Audit log with SCAN_CLEAN, SCAN_INFECTED and QUARANTINED events](docs/screenshots/audit-log.png) | ![Alarms, with the infected-file alarm in ALARM](docs/screenshots/alarms.png) |
| Audit log events | The infected-file alarm fired |

![The alarm email delivered through SNS](docs/screenshots/alarm-email.png)

**CI/CD:**

| | |
|---|---|
| ![CI run with three green jobs](docs/screenshots/ci-green.png) | ![Deploy workflow using OIDC, all steps green](docs/screenshots/deploy-oidc-green.png) |
| CI: unit-tests, terraform-checks, container-test | Manual deploy through OIDC, no stored key |

## Repository layout

```
src/presign/        presign Lambda (tenant validation, STS session policy, regional URL)
src/scanner/        ClamAV scanner: app.py and Dockerfile (container Lambda)
infra/              main Terraform stack (iam, lambdas, events, storage, monitoring)
infra/bootstrap/    separate stack and state: GitHub OIDC provider and deploy role
tests/              test_scanner.py, test_presign.py, container_test.sh, cross_tenant_proof.py
.github/workflows/  ci.yml (3 jobs), deploy-scanner.yml (manual, OIDC)
docs/               design decisions, daily log, proof output, screenshots
```

## Run it yourself

You need an AWS account, Terraform, Docker, Python 3.12 or newer, and an AWS CLI profile with permission to create the resources. Use a dedicated profile and never paste keys into a chat or commit them.

```powershell
# 1. Python environment and tests
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m pytest tests -v

# 2. Scanner image test (exit codes: clean 0, EICAR 1, missing file 2)
docker build --provenance=false -t silodrop-scanner:latest src/scanner
docker run --rm --entrypoint sh -v "${PWD}\tests:/t" silodrop-scanner:latest /t/container_test.sh

# 3. Create the ECR repository and push the image once
#    (Terraform reads the image from ECR, so the repository and an image must exist first)

# 4. Deploy the main stack
$env:AWS_PROFILE = "your-profile"
cd infra
terraform init
terraform plan -out=tfplan
terraform apply tfplan      # if it fails on aws_s3_bucket_notification, apply once more
```

Set the values in `infra/variables.tf` (name prefix, bucket names, alert email, scanner image repository) in a `terraform.tfvars` file, which is not committed. After the first apply, confirm the SNS subscription link that AWS emails you, or alarms will not reach you.

**Live test:** invoke the presign Lambda with `{"tenant_id": "tenant-a", "filename": "hello.txt"}`, then upload within 60 seconds:

```powershell
curl.exe -X PUT --data-binary "@hello.txt" "<upload_url>"
```

Check `<prefix>-documents` for status CLEAN. To test the fail-closed path without antivirus on your PC deleting the file, create the EICAR test file inside a throwaway container (`docker run --rm -it --entrypoint sh alpine`) and upload it from there. Then run `python tests\cross_tenant_proof.py`.

**CI deploy (optional):** apply `infra/bootstrap` (OIDC provider and deploy role), set the repository variable `AWS_DEPLOY_ROLE_ARN`, then run the **Deploy scanner image** workflow from the Actions tab.

**Tear down:**

```powershell
# empty the buckets first, or destroy fails on non-empty buckets
aws s3 rm s3://<uploads-bucket> --recursive
aws s3 rm s3://<quarantine-bucket> --recursive
cd infra            ; terraform destroy
cd bootstrap        ; terraform destroy
```

## Known limitations

- `tenant_id` comes from the request body. In production it would come from an authenticated identity, for example an API authorizer. Downstream, the scanner takes the tenant from the S3 key, which is trustworthy only because the session policy forces writes under that prefix.
- The tenant list is typed in several places (the handler allowlist and three IAM statements). Adding a tenant means editing all of them, unless it moves to one Terraform `locals` list.
- ClamAV signatures are baked into the image at build time, so they go stale until a rebuild. The fix is a scheduled rebuild.
- Terraform state is local. The production fix is a remote backend (S3 with locking).
- CI runs Python 3.12 and my laptop runs 3.13. The Lambda runtime comes from the container base image.
- If someone sets the Lambda log level to DEBUG, botocore writes the session token into CloudWatch. It stays at INFO.
- After a CI deploy, `terraform plan` shows a cosmetic `image_uri` change: state holds the commit-tag URI while Terraform computes the same image as a digest URI. Both point to the same image.
- The audit log is write-only for the scanner. Strict append-only also needs a condition so a write can never replace an existing item with the same key.

## What's next

SiloOps, a follow-up project built on top of SiloDrop: Step Functions tenant onboarding, per-tenant throttling and monitoring, cost tags and offboarding.
