# SiloDrop design decisions

A secure multi-tenant document pipeline on AWS (Mumbai, ap-south-1). "Multi-tenant" means many customers share one system, so tenant A must never touch tenant B's files.

Flow: presign Lambda, tenant uploads straight to private S3, S3 event, SQS queue, container Lambda running ClamAV, DynamoDB status. Infected files go to a quarantine bucket with an audit entry. Failures go to a dead-letter queue (DLQ), which triggers alarms and email through SNS.

---

## Phase 1: Foundations

**Region: Mumbai (ap-south-1), not Hyderabad.** Latency is about the same for documents. Data residency is the same, since both are in India. Mumbai is the more mature region for services. Cost is about the same. Most tutorials use Mumbai, which makes them easy to follow.

**The bucket stays private.** It holds customers' sensitive data, so there is no public access. Keys use proper trailing slashes (`tenant-a/`) because the prefix is later used for matching, both in the session policy and in code.

**Direct-to-S3 upload with presigned URLs.** Files never pass through our code, so there is nothing to scale or to leak in the Lambda.

**SQS between S3 and the scanner.** It gives buffering, retries and a place for failures to go (the DLQ).

**DynamoDB keys:** partition key `tenant_id`, sort key `object_key`. Rejected: a timestamp-based sort key. Trade-off: one very large tenant concentrates traffic on one partition.

**On-demand DynamoDB** instead of provisioned, because idle cost is zero.

**Separate role per function**, each with only the actions it needs. Rejected: one broad shared role.

**A separate `silodrop-cli` user for pushing images**, limited to ECR repositories named `silodrop-*`. One documented exception: `ecr:GetAuthorizationToken` cannot be limited to a resource.

**Container image (not zip) for ClamAV**, because of its size. Practised with a tiny image first.

---

## Phase 2: Tenant isolation with STS session policies

**Decision:** The presign Lambda assumes the tenant upload role for each request and passes a session policy that allows `s3:PutObject` on one tenant's prefix only. The presigned URL is signed with those temporary credentials.

**Why the role allows both tenants but each session gets one:** The role is the ceiling of what any session could ever do. The session policy is the per-request narrowing. An STS session receives the intersection of the two, so a session can never exceed the role, and a request for tenant-a can never touch tenant-b. One shared role avoids creating and maintaining a new role for every tenant.

**Why enforce this in IAM instead of only in code:** A check in the Lambda is only as good as the code. If the code has a bug, the check disappears. A session policy is enforced by AWS on every S3 call, so even a buggy or tricked Lambda cannot produce a URL that writes outside the tenant's prefix.

**Why the presign role has no S3 permission at all:** With a direct `s3:PutObject` in place, the function's own role would be a bypass around the session policy. Its only power is assuming the tenant role, narrowed to one tenant. I tested this: after removing the permission, uploads still worked, which showed the old permission was never needed.

**Why the tenant role trusts only the presign role:** No person, laptop or other service can become the tenant role. The only way to get a tenant-scoped credential is through the presign Lambda, which validates the request first.

**Why a control test:** The cross-tenant test (a tenant-a session writing to tenant-b) was denied. The control (same write, no session policy) succeeded. Without the control, a denial could be blamed on a typo or a broken role. With it, the only difference is the session policy. The final proof script repeats this with the IAM policy simulator and adds live checks through the deployed Lambda.

**Why validate before calling STS:** `RoleSessionName` accepts only a limited character set, so unvalidated input can crash the call. The handler checks `tenant_id` against an allowlist and **rejects** filenames containing `/` or `\`, starting with a dot, empty, or longer than 100 characters. Rejecting is clearer than silently rewriting the name, and it is easy to test. The session policy is the real boundary; validation is the first layer.

**Why a 60-second URL:** The URL expires at the earlier of its own expiry and the credentials' expiry. The credentials last 15 minutes (the STS minimum), so the 60-second URL expiry is what limits exposure. The URL is never logged, because it contains the session token.

**Why the S3 client pins the regional endpoint:** The bucket is regional. A URL signed for the global endpoint made S3 answer `TemporaryRedirect`, and the host is part of the signature, so the URL cannot be fixed by editing it. The handler builds the client with `s3.<region>.amazonaws.com` and virtual addressing, and a test asserts the URL host.

**Trade-off and known gap:** The caller still names the tenant in the request body. In production `tenant_id` must come from a verified identity, for example an API authorizer. Downstream, the scanner takes the tenant from the S3 key, which is trustworthy only because the session policy forces every write under that tenant's prefix. That is why tenant-from-key is a weakness if prefix enforcement ever fails.

---

## Phase 3: Failure handling, quarantine and alerting

**Fail closed.** The scanner treats exit code 0 as clean and 1 as infected. Anything else raises, so "could not scan" ends up in the DLQ. An unscanned file never gets a CLEAN record, and a scan error writes nothing.

**DLQ with `maxReceiveCount` 3.** A message gets three tries, then moves to the DLQ where it is visible and alarmed instead of retrying forever.

**Visibility timeout 720 s versus Lambda timeout 120 s.** AWS recommends a queue visibility timeout of at least six times the function timeout. If it were shorter than the function runs, a second copy of the message could become visible while the first is still being scanned. 720 s is 6 x 120 s.

**Scanner memory 2048 MB.** The measured peak was 1164 MB, and Lambda ties CPU to memory, so the extra headroom also makes scans faster.

**Quarantine bucket plus audit log.** Infected files are written to a separate bucket, away from the clean data. Every outcome (SCAN_CLEAN, SCAN_INFECTED, QUARANTINED) writes an audit event.

**The audit log is write-only for the scanner.** The scanner role has `dynamodb:PutItem` on the audit table and nothing else there (no `UpdateItem`, no `DeleteItem`, no read), so it can add events but cannot edit or delete them. One caveat: `PutItem` replaces an existing item that has the same key, so strict append-only also needs the condition `attribute_not_exists(event_id)` on the write. Event IDs contain a timestamp, so collisions are unlikely, but the condition is the real guarantee.

**Three alarms into SNS email:** infected file found (quarantine metric), scanner errors, and DLQ not empty. Tested end to end with an EICAR file: the quarantine alarm fired and the email arrived.

---

## Phase 4: Infrastructure as code and CI

**Terraform for the whole stack (`silodrop-tf`).** The pipeline I first built by hand in the console is now reproducible with one `apply` and removable with one `destroy`. The Terraform resources carry a `-tf` name so they ran next to the manual ones without clashing.

**Separate bootstrap state.** The GitHub OIDC provider and the deploy role live in `infra/bootstrap` with their own state, so destroying the main stack cannot remove the pipeline's access.

**OIDC instead of stored keys.** No long-lived AWS keys exist in GitHub. A workflow asks GitHub for a short-lived token and exchanges it for temporary AWS credentials. The deploy role's trust policy requires audience `sts.amazonaws.com` and a subject that identifies this repository and the `main` branch, so only workflows on main can assume it. Its permissions cover one ECR repository and one Lambda function.

**The OIDC subject matches on numeric IDs.** For this repository the token's `sub` is `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main`, not the plain name form. Terraform builds it from three variables (`github_repo`, `github_owner_id`, `github_repo_id`), so `github_repo` stays `OWNER/NAME`. Matching on IDs is also safer: if the repository is deleted and a new one takes the same name, it gets new IDs and cannot assume the role.

**Scanner image pinned by digest in Terraform.** The image that was tested is the image that is deployed, even if the `latest` tag moves.

**CI deploys with a commit-tag image URI, so `terraform plan` shows a cosmetic difference.** After a CI deploy, state holds the commit-tag URI while Terraform computes the same image as a digest URI. Both point to the same image hash, so I accepted this difference and documented it instead of adding `ignore_changes`, which would stop Terraform from managing the image at all.

**CI (`ci.yml`, three jobs):** unit-tests (pytest), terraform-checks (fmt and validate on both stacks), container-test (clean exits 0, EICAR exits 1, missing file exits 2). Deploying the scanner image is a separate manual workflow (`deploy-scanner.yml`).

**Tests use a fake STS, not moto.** moto does not enforce IAM, so the presign tests replace `sts` with a fake and assert on the arguments passed to `assume_role`, especially the session policy. The tests also isolate boto3 from the developer's real AWS config.

**Lambda log level stays INFO.** At DEBUG, botocore prints signing details including the session token into the logs.

---

## Mistakes and what they taught me

- **The committed presign handler was the old day 4 version.** It had no allowlist and no assume-role, and the IAM gave it no S3 permission, so it could not have worked with the new stack. Lesson: after rewriting code, confirm the file in git is the file that deploys.
- **Global S3 endpoint in the presigned URL.** S3 answered `TemporaryRedirect`. Lesson: pin the region and endpoint, and test the URL host.
- **A wrong variable name (`creds` vs `credentials`) caused a NameError.** Lesson: read the stack trace line and match names to the real code.
- **Slash-stripping let `a/b.txt` through as `ab.txt`.** It was safe but surprising. Lesson: reject bad input instead of rewriting it, and write the test first.
- **Tests failed on my own broken `~/.aws/credentials`.** Lesson: unit tests must not depend on the machine's AWS config.
- **DEBUG logging exposed the session token in a test.** Lesson: library debug logs can leak secrets; keep production at INFO.
- **The OIDC deploy was denied for two days with a correct-looking trust policy.** The token's subject contained numeric IDs I had not accounted for. Lesson: print the actual token claims instead of guessing.
- **A green deploy run had updated the wrong Lambda.** The workflow still pointed at the old console function. Lesson: verify the result in AWS (`LastModified` on both functions), not just the run status.

---

## Known limitations (also listed in the README)

- `tenant_id` comes from the request body. Production needs an authenticated identity.
- The tenant list is typed in several places (the handler allowlist and three IAM statements). One Terraform `locals` list would remove that.
- ClamAV signatures are baked into the image at build time, so they go stale until a rebuild. Fix: a scheduled rebuild.
- Terraform state is local. Fix: an S3 backend with locking.
- CI runs Python 3.12 and my laptop runs 3.13. The Lambda runtime is set by the container base image.
- If someone sets the Lambda log level to DEBUG, botocore writes the session token into CloudWatch.
- After a CI deploy, `terraform plan` shows a cosmetic `image_uri` change (same image, different URI form).
