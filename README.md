# SiloDrop

A multi-tenant file upload service on AWS. Users upload files directly to
S3 and every file is virus-scanned (ClamAV) before it is marked safe.

**Status:** In progress (Week 1 complete: upload, scan and store pipeline works).

## Architecture

User -> presign Lambda -> presigned URL -> S3 (tenant-a/, tenant-b/)
-> S3 event -> SQS queue -> scanner Lambda (container image, ClamAV)
-> DynamoDB (status: CLEAN / INFECTED / REJECTED_TOO_LARGE)

## How it works
1. A Lambda returns a short-lived presigned URL; the client uploads straight to S3.
2. S3 sends an event to SQS, which buffers uploads and retries failures.
3. The scanner downloads the file to /tmp, runs ClamAV, and records the result.
4. Fail closed: only exit code 0 is CLEAN; any error raises and is retried.

## Tech
S3, SQS, Lambda (zip and container image), ECR, DynamoDB, IAM, CloudWatch,
ClamAV 1.4, Python/boto3, Docker. Region: ap-south-1 (Mumbai).

## Measured results
- Scan duration: about 13.6-14.8 s per file (mostly loading virus signatures)
- Max memory used: 1164 MB (function set to 2048 MB)
- Image: 1.17 GB on disk, 355 MB compressed

## Security decisions
- Private bucket, Block Public Access on, encryption on
- Tenant taken from the object key, not trusted from the client
- Least-privilege IAM per function; documented exception: ECR GetAuthorizationToken
- Details in docs/design-decisions.md

## Known limitations
- tenant_id and filename are client-controlled in the presign function
- Presigned PUT cannot cap file size (consider presigned POST)
- Same filename overwrites; double-slash keys possible
- Shared role covers several tenants (Week 2: per-tenant IAM)
- No dead-letter queue or alarms yet (Week 3)
- Virus definitions are as fresh as the last image build
- Each scan reloads signatures (~14 s); clamd would fix this

## Roadmap
Week 2: tenant isolation via IAM. Week 3: DLQ and alarms.
Week 4: CI/CD with GitHub OIDC.