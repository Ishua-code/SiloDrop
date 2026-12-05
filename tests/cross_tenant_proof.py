"""Cross-tenant isolation proof for SiloDrop. Run against the DEPLOYED stack.

Why this does not call sts:AssumeRole itself: the tenant upload role trusts
only the presign role, so a laptop identity cannot become it (by design).
Instead the script proves isolation two ways:

  1. Live: ask the deployed presign Lambda for tenant-a URLs, use them against
     real S3, and check what is accepted or rejected.
  2. IAM engine: evaluate the tenant upload role's policy with and without the
     tenant-a session policy using the IAM policy simulator. This is a
     simulation, not a live S3 call, and the output says so.

Needs AWS credentials (set AWS_PROFILE=silodrop-tf) allowing lambda:InvokeFunction,
iam:GetRole and iam:SimulatePrincipalPolicy.
Prints PASS/FAIL per check. Never prints presigned URLs, credentials or ARNs.
Not collected by pytest and not run in CI (it needs a live stack).
"""
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

import boto3

REGION = os.environ.get("AWS_REGION", "ap-south-1")
FUNCTION = os.environ.get("PRESIGN_FUNCTION", "silodrop-tf-presign")
BUCKET = os.environ.get("BUCKET_NAME", "silodrop-tf-uploads-silodrop-s3-suffix")
ROLE_NAME = os.environ.get("UPLOAD_ROLE_NAME", "silodrop-tf-tenant-upload-role")

lam = boto3.client("lambda", region_name=REGION)
iam = boto3.client("iam")
results = []


def check(ok, text):
    results.append(ok)
    print(("PASS  " if ok else "FAIL  ") + text)


def presign(tenant, filename):
    """Invoke the deployed presign Lambda. Returns (statusCode, upload_url or None)."""
    resp = lam.invoke(
        FunctionName=FUNCTION,
        Payload=json.dumps({"tenant_id": tenant, "filename": filename}).encode(),
    )
    out = json.loads(resp["Payload"].read())
    status = out.get("statusCode")
    body = json.loads(out.get("body", "{}")) if status else {}
    return status, body.get("upload_url")


def put(url, data):
    """PUT bytes to a presigned URL and return the HTTP status code."""
    req = urllib.request.Request(url, data=data, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def swap_prefix(url, old, new):
    parts = urlsplit(url)
    path = parts.path.replace(f"/{old}/", f"/{new}/", 1)
    return urlunsplit(parts._replace(path=path))


def decision(role_arn, action, resource, session_policy=None):
    kwargs = dict(PolicySourceArn=role_arn, ActionNames=[action], ResourceArns=[resource])
    if session_policy:
        # A session policy narrows a role exactly like a permissions boundary:
        # the effective permissions are the intersection of the two.
        kwargs["PermissionsBoundaryPolicyInputList"] = [json.dumps(session_policy)]
    return iam.simulate_principal_policy(**kwargs)["EvaluationResults"][0]["EvalDecision"]


def main():
    print(f"SiloDrop cross-tenant proof: function={FUNCTION}, region={REGION}\n")

    print("Live checks (deployed presign Lambda and real S3)")
    status, url = presign("tenant-a", "proof.txt")
    check(status == 200 and bool(url), "presign for tenant-a returns an upload URL")
    if url:
        code = put(url, b"cross-tenant proof\n")
        check(code == 200, f"tenant-a URL uploads to tenant-a/proof.txt (got {code}, expected 200)")
        tampered = swap_prefix(url, "tenant-a", "tenant-b")
        code = put(tampered, b"this must be rejected\n")
        check(code == 403, f"same URL pointed at tenant-b/ is rejected (got {code}, expected 403)")

    for tenant, filename, label in [
        ("tenant-c", "hello.txt", "unknown tenant"),
        ("tenant-a", "../tenant-b/x", "path traversal filename"),
        ("tenant-a", "a/b.txt", "filename with a slash"),
    ]:
        s, _ = presign(tenant, filename)
        check(s == 400, f"{label} is rejected by the Lambda (got {s}, expected 400)")

    print("\nIAM evaluation (policy simulator, not a live S3 call)")
    role_arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    session = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": "s3:PutObject",
            "Resource": f"arn:aws:s3:::{BUCKET}/tenant-a/*",
        }],
    }
    key_a = f"arn:aws:s3:::{BUCKET}/tenant-a/proof.txt"
    key_b = f"arn:aws:s3:::{BUCKET}/tenant-b/proof.txt"

    d = decision(role_arn, "s3:PutObject", key_b)
    check(d == "allowed", f"control: the role alone may PutObject to tenant-b ({d})")
    d = decision(role_arn, "s3:PutObject", key_a, session)
    check(d == "allowed", f"tenant-a session may PutObject to tenant-a ({d})")
    d = decision(role_arn, "s3:PutObject", key_b, session)
    check(d != "allowed", f"tenant-a session may NOT PutObject to tenant-b ({d})")
    d = decision(role_arn, "s3:GetObject", key_a, session)
    check(d != "allowed", f"tenant-a session may NOT read objects ({d})")

    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
