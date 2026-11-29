
import os
import json
import boto3
from botocore.exceptions import ClientError

BUCKET = os.environ["BUCKET_NAME"]
ROLE_ARN = os.environ["UPLOAD_ROLE_ARN"]
REGION = os.environ.get("AWS_REGION", "ap-south-1")

# Create STS client
sts = boto3.client("sts", region_name=REGION)


# Assume the upload role, optionally with a session policy
def s3_client(session_policy=None):

    kwargs = {
        "RoleArn": ROLE_ARN,
        "RoleSessionName": "isolation-proof",
        "DurationSeconds": 900,
    }

    # Add tenant restriction if supplied
    if session_policy is not None:
        kwargs["Policy"] = json.dumps(session_policy)

    creds = sts.assume_role(**kwargs)["Credentials"]

    # Create S3 client using temporary credentials
    return boto3.client(
        "s3",
        region_name=REGION,
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )


# Attempt to upload a test file
def try_put(s3, key):

    try:
        s3.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=b"isolation proof"
        )
        return "ALLOWED"

    except ClientError as e:
        return "DENIED: " + e.response["Error"]["Code"]


def lambda_handler(event, context):

    # Session policy allows only tenant-a
    tenant_a_policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": "s3:PutObject",
            "Resource": f"arn:aws:s3:::{BUCKET}/tenant-a/*",
        }],
    }

    # First client: restricted to tenant-a
    s3_a = s3_client(tenant_a_policy)

    # Second client: no session policy
    s3_open = s3_client(None)

    return {
        "1 tenant-a session -> tenant-a key":
            try_put(s3_a, "tenant-a/proof-ok.txt"),

        "2 tenant-a session -> tenant-b key":
            try_put(s3_a, "tenant-b/proof-denied.txt"),

        "3 control, no session policy -> tenant-b key":
            try_put(s3_open, "tenant-b/proof-control.txt"),
    }




"""Status: Succeeded
Test Event Name: hello-world

Response:
{
  "1 tenant-a session -> tenant-a key": "ALLOWED",
  "2 tenant-a session -> tenant-b key": "DENIED: AccessDenied",
  "3 control, no session policy -> tenant-b key": "ALLOWED"
}"""