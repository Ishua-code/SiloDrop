# SiloDrop

A secure, multi-tenant document upload pipeline on AWS. Tenants upload files through short-lived presigned URLs, every file is virus-scanned by ClamAV running in a container-image Lambda, and the result is recorded in DynamoDB. Tenant isolation is enforced by IAM, not just by application code.

> **Status:** Phases 1-2 complete (working pipeline and IAM-enforced tenant isolation). Phase 3 (DLQ and alarms) and Phase 4 (CI/CD with GitHub OIDC) are planned. See [Roadmap](#roadmap).

Region: Mumbai (`ap-south-1`) only. Built and tested by hand in the console first so that every component is understood before it is automated.

---

## Architecture

```mermaid
flowchart LR
    C[Client] -->|1. tenant_id + filename| P[Presign Lambda]
    P -->|2. AssumeRole + tenant session policy| STS[STS]
    STS -->|3. temporary credentials| P
    P -->|4. presigned PUT URL, 60 s| C
    C -->|5. PUT file| S3[(Private S3 bucket<br/>tenant-a/ tenant-b/)]
    S3 -->|6. S3 event| Q[SQS silodrop-uploads]
    Q -->|7. batch size 1| S[Scanner Lambda<br/>container image + ClamAV]
    S -->|8. GetObject| S3
    S -->|9. status, signature, scanned_at| D[(DynamoDB<br/>silodrop-documents)]
```

### Flow in words

1. The client asks the presign Lambda for an upload URL, giving a `tenant_id` and a `filename`.
2. The Lambda validates both, then assumes a tenant upload role with a **session policy** that allows `s3:PutObject` on that one tenant's prefix only.
3. It signs a presigned PUT URL with those temporary credentials. The URL expires after 60 seconds.
4. The client uploads straight to S3. The file never passes through a Lambda.
5. S3 sends an event to SQS, which buffers and retries.
6. The scanner Lambda (container image with ClamAV) downloads the object, scans it, and writes the result to DynamoDB.

---

## AWS components

| Component | Detail |
|---|---|
| S3 | Private bucket, prefixes `tenant-a/` and `tenant-b/`, SSE-S3 default encryption |
| Presign Lambda | Validates input, assumes tenant role with a per-tenant session policy, returns presigned PUT (60 s) |
| Tenant upload role | Allows `s3:PutObject` on both tenant prefixes; each session is narrowed to one |
| SQS `silodrop-uploads` | Visibility timeout 720 s (6x the scanner timeout), buffers uploads and retries failures |
| Scanner Lambda `silodrop-scanner` | Container image from ECR, 2048 MB, 120 s timeout, batch size 1 |
| ECR `silodrop-scanner` | Lifecycle rule to expire old images |
| DynamoDB `silodrop-documents` | Partition key `tenant_id`, sort key `object_key`, on-demand capacity |
| CloudWatch Logs | Retention set to 1 week |
| Billing guard | $2 monthly budget alarm |

### DynamoDB record

| Attribute | Meaning |
|---|---|
| `tenant_id` (PK) | Tenant, taken from the first segment of the object key |
| `object_key` (SK) | Full S3 key |
| `status` | `CLEAN`, `INFECTED`, or `REJECTED_TOO_LARGE` |
| `signature` | Malware signature name when infected |
| `scanned_at` | Scan timestamp |

Early stub records used `scan_status`. That attribute is retired; see `docs/design_decisions.md`.

---

## Security design

- **Private bucket, no public access.** Uploads happen only through presigned URLs.
- **Short-lived URLs.** 60-second expiry. The temporary credentials behind them last 15 minutes, but the shorter clock wins.
- **Tenant isolation enforced by IAM.** Each upload URL is signed with credentials whose session policy allows exactly one tenant prefix. A bug in the presign code cannot produce a URL that writes to another tenant's prefix.
- **Presign Lambda holds no S3 permission of its own.** Its only power is to assume the tenant role, narrowed per tenant.
- **Input validation.** `tenant_id` must be in an allowlist. Filenames have slashes removed, must not start with a dot, and are capped in length.
- **Least privilege on the scanner role.** `s3:GetObject` on the tenant prefixes only, SQS receive/delete on the one queue, `dynamodb:UpdateItem` on the one table, logs scoped to its own log group.
- **Fail closed.** Only ClamAV exit code 0 is recorded as clean. Exit code 1 is infected. Any other result raises an error, so a file that could not be scanned is never marked clean.
- **Size limit.** Objects over 50 MB are rejected before scanning.
- **Temp file hygiene.** The scan target in `/tmp` is deleted in a `finally` block.
- **Encryption at rest.** SSE-S3 default encryption on the bucket.
- **No long-lived keys in the pipeline.** The CLI access key used for image pushes was created for that task and deleted afterward.

### Tenant isolation proof

A throwaway Lambda assumed the tenant role with a tenant-a session policy and tried real writes with those credentials:

| Test | Result |
|---|---|
| tenant-a session writes to a `tenant-a/` key | ALLOWED |
| tenant-a session writes to a `tenant-b/` key | DENIED (`AccessDenied`) |
| Control: role assumed without a session policy writes to a `tenant-b/` key | ALLOWED |

The control shows that the denial comes from the session policy and not from a typo or a missing permission. The proof code is in `src/isolation-proof/`.

---

## Measured results

All numbers below were measured on the deployed pipeline.

| Measurement | Value |
|---|---|
| ClamAV version | 1.4.6 |
| Signatures loaded | 3,628,228 |
| Container image size | 1.17 GB on disk, 355 MB compressed |
| Scan duration | about 13.6-14.8 s per invocation (billed 13.6-15.5 s) |
| Where the time goes | almost entirely loading virus signatures |
| Peak memory used | 1164 MB (function set to 2048 MB) |

### Tests performed

- Clean file: recorded `CLEAN` on AWS.
- EICAR test file: recorded `INFECTED` with signature `Eicar-Test-Signature` on AWS. The EICAR file was created inside a container, never on a developer workstation.
- ClamAV exit codes confirmed: 0 clean, 1 infected, 2 error (a missing file reports "Infected files: 0" even though nothing was scanned, which is why only exit code 0 counts as clean).
- Scanner runs correctly as a non-root user.
- Memory break test at 512 MB.
- Zero-byte file test.
- Presign input validation: a traversal-style filename (`../X`) is rejected with a 400.
- End-to-end upload with the Phase 2 presign flow, with the presign role's direct S3 permission removed, still reaches `CLEAN`.

---

## Repository layout

```
silodrop/
  README.md
  docs/
    daily-log.md          what was built each day, errors and fixes
    design_decisions.md   why each choice was made, with trade-offs
  src/
    presign/              presign Lambda (tenant role + session policy)
    scanner/              scanner Lambda, Dockerfile, ClamAV
    isolation-proof/      cross-tenant proof script
    processor/            original stub scanner (trigger disabled)
    container-hello/      Day 7 container Lambda learning exercise
```

---

## Known limitations

These are documented on purpose. Each one has a planned fix or a stated reason it is out of scope.

1. **Tenant identity is client-asserted.** The session policy stops a URL from leaving its tenant prefix, but the caller still chooses which tenant to request. There is no authentication layer yet. The fix is deriving the tenant from a verified identity token.
2. **Presigned PUT cannot cap upload size.** The scanner rejects objects over 50 MB after upload. A presigned POST with a size condition would enforce the limit at upload time.
3. **Same filename overwrites.** Two uploads with the same name map to the same key. Unique key prefixes or object versioning would fix this.
4. **No dead-letter queue or alarms yet.** A message that keeps failing is retried until the queue's retention expires. Planned for Phase 3.
5. **Stale virus definitions.** Definitions are baked into the image at build time. A scheduled image rebuild is future work.
6. **About 14 s of signature loading per scan.** Running `clamd` as a long-lived daemon would remove the repeated load, at the cost of a different deployment model.
7. **Scanner role spans tenants by design.** The scanner is a service that must read every tenant's prefix, so it can read both. It cannot write to S3.
8. **Manual deployment.** Components were built by hand in the console. Automation is planned.

---

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Upload, SQS, container ClamAV scanner, DynamoDB | Done |
| 2 | Tenant isolation enforced by IAM, cross-tenant proof | Done |
| 3 | Dead-letter queue and CloudWatch alarms | Planned |
| 4 | CI/CD with GitHub Actions and OIDC (no stored AWS keys) | Planned |

After Phase 4: final documentation pass and a write-up of lessons learned.

---

## What I learned

- Why a queue sits between S3 and the scanner: durability, buffering, concurrency control, and retries.
- How the SQS visibility timeout interacts with the Lambda timeout, and why it must be several times larger.
- Why "no error" is not the same as "scanned": ClamAV's exit codes and failing closed.
- How IAM session policies intersect with a role's permissions, and why that is a stronger boundary than checking a tenant name in code.
- That DynamoDB is schemaless, so a misspelled attribute name fails silently instead of raising an error.
