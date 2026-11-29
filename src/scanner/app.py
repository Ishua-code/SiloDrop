import json
import os
import subprocess
import uuid                                         # NEW: unique ids for audit entries
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3

MAX_FILE_SIZE = 50 * 1024 * 1024      # 50 MB: write your reason in design-decisions.md
TEMP_FILE = "/tmp/scan-target"
SCAN_TIMEOUT = 100                    # below the 120 s function timeout
LOCAL_TEST = os.environ.get("LOCAL_TEST") == "1"

# NEW: maps a scan status to the event name stored in the audit log
AUDIT_EVENT = {
    "CLEAN": "SCAN_CLEAN",
    "INFECTED": "SCAN_INFECTED",
    "REJECTED_TOO_LARGE": "REJECTED_TOO_LARGE",
}

if not LOCAL_TEST:                    # no AWS clients needed for local testing
    s3 = boto3.client("s3")
    dynamodb = boto3.resource("dynamodb")
    table = dynamodb.Table(os.environ["TABLE_NAME"])
    audit_table = dynamodb.Table(os.environ["AUDIT_TABLE"])        # NEW
    QUARANTINE_BUCKET = os.environ["QUARANTINE_BUCKET"]            # NEW


def parse_signature(stdout):
    # Line looks like: "/tmp/scan-target: Eicar-Test-Signature FOUND"
    for line in stdout.splitlines():
        if line.endswith(" FOUND"):
            return line.split(": ", 1)[1].removesuffix(" FOUND")
    return None


def scan(bucket, key):
    try:
        if not LOCAL_TEST:
            s3.download_file(bucket, key, TEMP_FILE)

        result = subprocess.run(
            ["clamscan", TEMP_FILE],
            capture_output=True,
            text=True,
            timeout=SCAN_TIMEOUT,
        )

        if result.returncode == 0:
            return "CLEAN", None
        if result.returncode == 1:
            return "INFECTED", parse_signature(result.stdout)
        raise RuntimeError(f"ClamAV failed, exit={result.returncode}: {result.stderr}")
    finally:
        if os.path.exists(TEMP_FILE) and not LOCAL_TEST:
            os.remove(TEMP_FILE)


def update_document(tenant, key, status, signature):
    # Same update as before, moved into its own function (latest status per file)
    table.update_item(
        Key={"tenant_id": tenant, "object_key": key},
        UpdateExpression="SET #s = :s, signature = :sig, scanned_at = :t",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":s": status,
            ":sig": signature,
            ":t": datetime.now(timezone.utc).isoformat(),
        },
    )


def write_audit(tenant, key, event, signature, message_id, request_id):
    # NEW: append-only history. The role may only PutItem on this table, so entries
    # can never be changed or deleted. The condition refuses to overwrite an existing id.
    now = datetime.now(timezone.utc).isoformat()
    item = {
        "tenant_id": tenant,
        "event_id": f"{now}#{uuid.uuid4().hex}",   # sorts by time within a tenant
        "object_key": key,
        "event": event,
        "sqs_message_id": message_id,
        "request_id": request_id,
    }
    if signature:
        item["signature"] = signature
    audit_table.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(event_id)",
    )


def quarantine(bucket, key, tenant, signature, message_id, request_id):
    # NEW: copy to the quarantine bucket, record it, and delete the original LAST.
    # Why last: if any step fails we raise and SQS retries the message. A retry
    # downloads the original file again, so the original must still exist until
    # the very end. Copy and delete are both safe to repeat.
    s3.copy_object(
        Bucket=QUARANTINE_BUCKET,
        Key=key,
        CopySource={"Bucket": bucket, "Key": key},
    )
    write_audit(tenant, key, "QUARANTINED", signature, message_id, request_id)
    s3.delete_object(Bucket=bucket, Key=key)
    print(f"Quarantined: tenant={tenant}")


def lambda_handler(event, context):
    for record in event["Records"]:
        body = json.loads(record["body"])
        if "Records" not in body:
            print("Skipping non-upload message")
            continue

        message_id = record.get("messageId")                       # NEW
        request_id = context.aws_request_id if context else None   # NEW

        for s3_record in body["Records"]:
            bucket = s3_record["s3"]["bucket"]["name"]
            key = unquote_plus(s3_record["s3"]["object"]["key"])
            size = s3_record["s3"]["object"].get("size")
            tenant = key.split("/")[0]
            print(f"tenant={tenant} key={key} size={size}")

            if size is None:
                raise ValueError("Missing object size")

            if size > MAX_FILE_SIZE:
                status, signature = "REJECTED_TOO_LARGE", None
            else:
                status, signature = scan(bucket, key)

            if LOCAL_TEST:
                print(f"LOCAL_TEST: would write status={status} signature={signature}")
                if status == "INFECTED":
                    print("LOCAL_TEST: would quarantine the file")
                continue

            update_document(tenant, key, status, signature)
            write_audit(tenant, key, AUDIT_EVENT[status], signature, message_id, request_id)
            print(f"DynamoDB updated: tenant={tenant} status={status}")

            if status == "INFECTED":
                quarantine(bucket, key, tenant, signature, message_id, request_id)

    return {"statusCode": 200, "body": "Scanning completed"}
