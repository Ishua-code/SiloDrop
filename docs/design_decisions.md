The Region----I picked Mumbai rather than Hyderabad, because of factors such as Latency (not much diff for documents), data residency (the laws of the country both India only so no problem), Service region (Mumbai is more service mature than Hyderabad), cost (more or less same) and the tutorials most use Mumbai(so easy to refer)

The Bucket---Should stay private as we use customers sensitive data(no public access)
Use the trailing salshes properly----later used for String Matching.

Direct-to-S3 upload with presigned URLs. Files never pass through our code.

SQS between S3 and Lambda: buffering, retries, and a place for failures (DLQ comes in Week 3).

Tenant comes from the object key, not from anything the client claims.

Partition key tenant_id, sort key object_key. Rejected: timestamp-based sort key. Trade-off: one very large tenant concentrates traffic.

On-demand DynamoDB instead of provisioned, because idle cost is zero.

Separate role per function, each with only the actions it needs. Rejected: reusing one broad role.

A separate silodrop-cli user for pushing images, limited to ECR repositories named silodrop-*. One documented exception: ecr:GetAuthorizationToken can't be limited to a resource.

Container image (not zip) for ClamAV, because of its size. Practised with a tiny image first.


## Phase 2: Tenant isolation with STS session policies

**Decision:** The presign Lambda assumes `silodrop-tenant-upload-role` for each request and passes a session policy that allows `s3:PutObject` on one tenant's prefix only. The presigned URL is signed with those temporary credentials.

**Why the role allows both tenants but each session gets one:** The role is the ceiling of what any session could ever do. The session policy is the per-request narrowing. An STS session receives the intersection of the two, so a session can never exceed the role, and a request for tenant-a can never touch tenant-b. Keeping one role instead of one role per tenant avoids creating and maintaining a new role for every tenant.

**Why enforce this in IAM instead of only in code:** A check in the Lambda code is only as good as the code. If the code has a bug, the check disappears. A session policy is enforced by AWS on every S3 call, so even a buggy or tricked Lambda cannot produce a URL that writes outside the tenant's prefix.

**Why the presign role lost its direct `s3:PutObject`:** With the old permission in place, the function's own role was a bypass around the session policy. Removing it means the function can only act through the narrowed tenant role. I tested this: after the removal, uploads still worked, which also showed the old permission was no longer needed.

**Why a control test:** The cross-tenant test (tenant-a session writing to tenant-b) was denied. The control (no session policy, same write) succeeded. Without the control, a denial could be blamed on a typo or a broken role. With it, the only difference is the session policy.

**Why validate the tenant and filename first:** `RoleSessionName` only accepts a limited character set, so unvalidated input can crash the call. An allowlist and filename sanitizing also stop the double-slash keys that appeared in earlier data. A filename that starts with a dot is rejected to avoid odd keys like `..x`.

**Why a 60-second URL:** The URL expires at the earlier of its own expiry and the credentials' expiry. The credentials last 15 minutes (the STS minimum), so the 60-second URL expiry is what limits exposure.

**Trade-off and known gap:** This does not authenticate who is asking. The caller still names the tenant, so the tenant must come from a verified identity (for example a signed login token) to close that gap. This is listed in the README limitations.

**Mistakes and what they taught me:** (add yours here, for example the `../X` test returning 400 because my test expectation was written before the dot rule existed.)