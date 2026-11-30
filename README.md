SiloDrop

A secure, multi-tenant document upload pipeline on AWS. Tenants upload files through short-lived presigned URLs, every file is virus-scanned by ClamAV running in a container-image Lambda, infected files are moved to a separate quarantine bucket, and every outcome is recorded in an append-only audit log. Tenant isolation is enforced by IAM, not just by application code, and failures raise alerts by email.

Status: Phases 1-3 complete (working pipeline, IAM-enforced tenant isolation, failure handling and monitoring). Phase 4 (Terraform, tests, CI/CD with GitHub OIDC) is planned. See Roadmap.

Region: Mumbai (ap-south-1) only. Built and tested by hand in the console first so that every component is understood before it is automated.

Architecture
1. tenant_id + filename
2. AssumeRole + tenantsession policy
3. temporary credentials
4. presigned PUT URL, 60 s
5. PUT file
6. S3 event
7. batch size 1
after 3 failed receives
8. GetObject
9. latest status
10. append event
11. infected: copy, thendelete
email
Client
Presign Lambda
STS
Private S3 buckettenant-a/ tenant-b/
SQS silodrop-uploads
Scanner Lambdacontainer image + ClamAV
SQS dead-letter queue
DynamoDBsilodrop-documents
DynamoDBsilodrop-audit-log
Quarantine bucket
CloudWatch alarms
SNS topic silodrop-alerts
Flow in words
The client asks the presign Lambda for an upload URL, giving a tenant_id and a filename.
The Lambda validates both, then assumes a tenant upload role with a session policy that allows s3:PutObject on that one tenant's prefix only.
It signs a presigned PUT URL with those temporary credentials. The URL expires after 60 seconds.
The client uploads straight to S3. The file never passes through a Lambda.
S3 sends an event to SQS, which buffers and retries.
The scanner Lambda (container image with ClamAV) downloads the object, scans it, and writes the latest result to DynamoDB.
Every outcome is also appended to the audit table.
If the file is infected, the scanner copies it to the quarantine bucket and deletes the original, as the last step.
A message that fails three times moves to a dead-letter queue. CloudWatch alarms send an email when that happens, when the scanner errors, or when a file is quarantined.
AWS components
Component	Detail
S3 upload bucket	Private, prefixes tenant-a/ and tenant-b/, SSE-S3 default encryption. Event notification covers object-created events only
S3 quarantine bucket	Private, SSE-S3, lifecycle rule expires objects (30 days), no event notifications
Presign Lambda	Validates input, assumes tenant role with a per-tenant session policy, returns presigned PUT (60 s)
Tenant upload role	Allows s3:PutObject on both tenant prefixes; each session is narrowed to one
SQS silodrop-uploads	Visibility timeout 720 s (6x the scanner timeout), buffers uploads and retries failures
SQS silodrop-uploads-dlq	Dead-letter queue, maxReceiveCount 3, 14-day retention
Scanner Lambda silodrop-scanner	Container image from ECR, 2048 MB, 120 s timeout, batch size 1
ECR silodrop-scanner	Lifecycle rule to expire old images
DynamoDB silodrop-documents	Latest status per file. Partition key tenant_id, sort key object_key, on-demand
DynamoDB silodrop-audit-log	Append-only event history. Partition key tenant_id, sort key event_id, on-demand
SNS silodrop-alerts	Email subscription that receives alarm notifications
CloudWatch alarms	silodrop-dlq-not-empty, silodrop-scanner-errors, silodrop-infected-file-found
CloudWatch Logs	Retention set to 1 week; a metric filter counts quarantined files
Billing guard	$2 monthly budget alarm
DynamoDB records

silodrop-documents (latest state per file)

Attribute	Meaning
tenant_id (PK)	Tenant, taken from the first segment of the object key
object_key (SK)	Full S3 key
status	CLEAN, INFECTED, or REJECTED_TOO_LARGE
signature	Malware signature name when infected
scanned_at	Scan timestamp

Early stub records used scan_status. That attribute is retired; see docs/design_decisions.md.

silodrop-audit-log (history, never updated)

Attribute	Meaning
tenant_id (PK)	Tenant
event_id (SK)	Timestamp plus a unique id, so each tenant's events sort by time
event	SCAN_CLEAN, SCAN_INFECTED, QUARANTINED, or REJECTED_TOO_LARGE
object_key	Full S3 key
signature	Present when infected
sqs_message_id, request_id	Links an entry to the queue message and the Lambda invocation
Security design
Private buckets, no public access. Uploads happen only through presigned URLs.
Short-lived URLs. 60-second expiry. The temporary credentials behind them last 15 minutes, but the shorter clock wins.
Tenant isolation enforced by IAM. Each upload URL is signed with credentials whose session policy allows exactly one tenant prefix. A bug in the presign code cannot produce a URL that writes to another tenant's prefix.
Presign Lambda holds no S3 permission of its own. Its only power is to assume the tenant role, narrowed per tenant.
Input validation. tenant_id must be in an allowlist. Filenames have slashes removed, must not start with a dot, and are capped in length.
Least privilege on the scanner role. Read on the two tenant prefixes, write to the quarantine bucket, delete on the tenant prefixes, UpdateItem on the documents table, PutItem only on the audit table, SQS receive/delete on the one queue, logs scoped to its own log group. It cannot read the quarantine bucket and cannot change or delete audit entries.
Fail closed. Only ClamAV exit code 0 is recorded as clean. Exit code 1 is infected. Any other result raises an error, so a file that could not be scanned is never marked clean.
Quarantine order. Copy to quarantine, record the event, delete the original last. A retry downloads the original again, so it must still exist until the end. Copy and delete are safe to repeat.
Failures are kept, not lost. After three failed receives a message moves to the dead-letter queue instead of retrying until it expires.
Append-only audit log. The scanner role may only add entries, enforced by IAM. A conditional write refuses to overwrite an existing entry.
Size limit. Objects over 50 MB are rejected before scanning.
Temp file hygiene. The scan target in /tmp is deleted in a finally block.
No long-lived keys in the pipeline. The CLI access key used for image pushes is created for the push and deleted straight afterwards.
Tenant isolation proof

A throwaway Lambda assumed the tenant role with a tenant-a session policy and tried real writes with those credentials:

Test	Result
tenant-a session writes to a tenant-a/ key	ALLOWED
tenant-a session writes to a tenant-b/ key	DENIED (AccessDenied)
Control: role assumed without a session policy writes to a tenant-b/ key	ALLOWED

The control shows that the denial comes from the session policy and not from a typo or a missing permission. The proof code is in src/isolation-proof/.

Quarantine and audit proof

An EICAR test file (created inside a container, never on a workstation) was uploaded through the presign flow:

the file was removed from the upload bucket and present in the quarantine bucket
silodrop-documents recorded INFECTED with signature Eicar-Test-Signature
silodrop-audit-log recorded SCAN_INFECTED and QUARANTINED for the same invocation, about 60 ms apart
an earlier attempt, made while the quarantine permission was still wrong, left a SCAN_INFECTED entry with no QUARANTINED entry after it, which shows the audit log keeps failures as well as successes
Monitoring
Alarm	Watches	Fires when
silodrop-dlq-not-empty	SQS ApproximateNumberOfMessagesVisible on the dead-letter queue	at least 1 message in 1 minute
silodrop-scanner-errors	Lambda Errors for silodrop-scanner	at least 1 error in 5 minutes
silodrop-infected-file-found	Custom metric Silodrop / QuarantinedFiles, from a log metric filter	at least 1 quarantine in 5 minutes

All three notify the silodrop-alerts SNS topic and treat missing data as not breaching, so a quiet queue does not look like a problem. Each alarm was triggered on purpose during testing (a non-JSON message, a message sent directly to the dead-letter queue, and a fresh EICAR upload) and reached the ALARM state.

Measured results

All numbers below were measured on the deployed pipeline.

Measurement	Value
ClamAV version	1.4.6
Signatures loaded	3,628,228
Container image size	1.17 GB on disk, 355 MB compressed
Scan duration	about 13.6-14.8 s per invocation (billed 13.6-15.5 s)
Where the time goes	almost entirely loading virus signatures
Peak memory used	1164 MB (function set to 2048 MB)
Tests performed
Clean file: recorded CLEAN on AWS.
EICAR test file: recorded INFECTED with signature Eicar-Test-Signature, then moved to quarantine.
ClamAV exit codes confirmed: 0 clean, 1 infected, 2 error (a missing file reports "Infected files: 0" even though nothing was scanned, which is why only exit code 0 counts as clean).
Scanner runs correctly as a non-root user.
Memory break test at 512 MB.
Zero-byte file test.
Presign input validation: a traversal-style filename (../X) is rejected with a 400.
End-to-end upload with the Phase 2 presign flow, with the presign role's direct S3 permission removed, still reaches CLEAN.
Poison message test: a non-JSON message failed in the scanner and was moved to the dead-letter queue.
Alarm tests: all three alarms reached ALARM when triggered.
Repository layout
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
What went wrong along the way

Mistakes are kept in docs/daily-log.md on purpose. A few examples:

A policy was created but not attached, so the SQS trigger failed.
The scanner ran at the default 128 MB / 3 s and was killed.
A DynamoDB attribute was named status in code and scan_status in data. DynamoDB is schemaless, so there was no error, only silently missing data.
A new image was deployed before its new environment variables existed, so the function crashed at startup. Nothing was recorded as clean, because the system fails closed.
The audit write failed with AccessDenied until the scanner policy was corrected, and the message was retried instead of lost.
Real data contained double-slash keys (tenant-b//file), which led to filename sanitizing.
Known limitations

These are documented on purpose. Each one has a planned fix or a stated reason it is out of scope.

Tenant identity is client-asserted. The session policy stops a URL from leaving its tenant prefix, but the caller still chooses which tenant to request. There is no authentication layer yet. The fix is deriving the tenant from a verified identity token.
Presigned PUT cannot cap upload size. The scanner rejects objects over 50 MB after upload. A presigned POST with a size condition would enforce the limit at upload time.
Same filename overwrites. Two uploads with the same name map to the same key. Unique key prefixes or object versioning would fix this.
Unscanned and oversized files stay in the upload bucket. Files are readable between upload and scan, and REJECTED_TOO_LARGE files stay indefinitely. Anything that consumes files must trust only records with status = CLEAN. Only infected files are quarantined.
Audit logging is at-least-once. A retried message can write a second entry for the same scan.
Dead-letter messages need manual handling. There is no automated redrive. A person inspects the message, fixes the cause, and replays it.
Alerts are minimal. They go to one email address, there is no notification when an alarm clears, and the infected-file alarm depends on one log line, so changing the text of that print would silence it without warning.
Stale virus definitions. Definitions are baked into the image at build time. A scheduled image rebuild is future work.
About 14 s of signature loading per scan. Running clamd as a long-lived daemon would remove the repeated load, at the cost of a different deployment model.
Scanner role spans tenants by design. The scanner is a service that must read every tenant's prefix. It can also delete from those prefixes, which quarantine requires.
Manual deployment. Components were built by hand in the console. Phase 4 automates this.
Roadmap
Phase	Scope	Status
1	Upload, SQS, container ClamAV scanner, DynamoDB	Done
2	Tenant isolation enforced by IAM, cross-tenant proof	Done
3	Dead-letter queue, quarantine bucket, audit log, CloudWatch alarms with SNS	Done
4	Terraform, pytest with moto, CI/CD with GitHub Actions and OIDC (no stored AWS keys)	Planned

After Phase 4: final documentation pass and a write-up of lessons learned.

What I learned
Why a queue sits between S3 and the scanner: durability, buffering, concurrency control, and retries.
How the SQS visibility timeout interacts with the Lambda timeout, and why it must be several times larger.
Why "no error" is not the same as "scanned": ClamAV's exit codes and failing closed.
How IAM session policies intersect with a role's permissions, and why that is a stronger boundary than checking a tenant name in code.
That DynamoDB is schemaless, so a misspelled attribute name fails silently instead of raising an error.
Why a dead-letter queue turns silent retries into visible failures, and why the order of steps matters when a retry has to find the original file again.
How a limited IAM permission (PutItem only) makes a log append-only, and how a read-only-by-nobody bucket keeps dangerous files out of reach.
That a deploy can fail because of configuration and not code, and that failing closed turns that failure into a harmless one.