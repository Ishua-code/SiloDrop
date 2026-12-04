import os
import json
import logging
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)  # keep at INFO: DEBUG makes botocore log the session token

# Environment variables
BUCKET = os.environ["BUCKET_NAME"]
UPLOAD_ROLE_ARN = os.environ["UPLOAD_ROLE_ARN"]
REGION = os.environ.get("AWS_REGION", "ap-south-1")

# Allowed tenants
ALLOWED_TENANTS = {"tenant-a", "tenant-b"}

MAX_FILENAME_LEN = 100
URL_EXPIRY_SECONDS = 60

# AWS STS client (created once, reused across invocations)
sts = boto3.client("sts", region_name=REGION)


def response(status, payload):
    return {"statusCode": status, "body": json.dumps(payload)}


def lambda_handler(event, context):

    # STEP 1: Validate tenant and filename
    tenant = event.get("tenant_id")
    filename = event.get("filename")

    if not isinstance(tenant, str) or tenant not in ALLOWED_TENANTS:
        return response(400, {"error": "Invalid tenant"})

    if not isinstance(filename, str):
        return response(400, {"error": "Invalid filename"})

    # Reject path separators outright instead of silently rewriting the name
    if "/" in filename or "\\" in filename:
        return response(400, {"error": "Invalid filename"})

    filename = filename.strip()

    if not filename or filename.startswith(".") or len(filename) > MAX_FILENAME_LEN:
        return response(400, {"error": "Invalid filename"})

    # STEP 2: Build tenant-specific session policy
    session_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": "s3:PutObject",
                "Resource": f"arn:aws:s3:::{BUCKET}/{tenant}/*"
            }
        ]
    }

    # STEP 3: Assume the tenant upload role with the narrowed policy
    try:
        assumed_role = sts.assume_role(
            RoleArn=UPLOAD_ROLE_ARN,
            RoleSessionName=f"presign-{tenant}",
            DurationSeconds=900,
            Policy=json.dumps(session_policy)
        )
    except ClientError as e:
        # Log the real reason for us; return nothing detailed to the caller
        logger.error("AssumeRole failed: %s", e.response["Error"]["Code"])
        return response(500, {"error": "Could not create upload URL"})

    # STEP 4: Extract temporary credentials and build a regional S3 client
    credentials = assumed_role["Credentials"]

    s3 = boto3.client(
        "s3",
        region_name=REGION,
        endpoint_url=f"https://s3.{REGION}.amazonaws.com",
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )

    # STEP 5: Build S3 key
    key = f"{tenant}/{filename}"

    # STEP 6: Generate presigned URL (never log it: it contains the session token)
    try:
        url = s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": BUCKET, "Key": key},
            ExpiresIn=URL_EXPIRY_SECONDS
        )
    except ClientError as e:
        logger.error("Presign failed: %s", e.response["Error"]["Code"])
        return response(500, {"error": "Could not create upload URL"})

    logger.info("Issued upload URL for tenant=%s", tenant)

    return response(200, {"upload_url": url})
