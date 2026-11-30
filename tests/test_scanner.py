"""Unit tests for the SiloDrop scanner Lambda (src/scanner/app.py).

AWS is faked in memory with moto, and ClamAV's result is faked, so these tests
check OUR logic only: exit-code handling, fail-closed behaviour, records written,
and quarantine ordering. They do not prove the live AWS setup works (IAM,
environment variables, the real ClamAV binary); the container test and the
end-to-end smoke test cover that later.

Run from the repo root:  pytest -v
"""

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from moto import mock_aws

# Works no matter which folder pytest is started from
SCANNER_DIR = Path(__file__).resolve().parent.parent / "src" / "scanner"

UPLOAD_BUCKET = "upload-bucket"
QUARANTINE_BUCKET = "quarantine"
EICAR_OUTPUT = "scan-target: Eicar-Test-Signature FOUND"


# --------------------------------------------------------------------------
# Fixture: fake AWS + the scanner module imported AFTER the fakes exist
# --------------------------------------------------------------------------

@pytest.fixture
def scanner(monkeypatch, tmp_path):
    # Dummy credentials: boto3 wants some, moto never contacts real AWS
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")

    # The names app.py reads when it is imported
    monkeypatch.setenv("TABLE_NAME", "docs")
    monkeypatch.setenv("AUDIT_TABLE", "audit")
    monkeypatch.setenv("QUARANTINE_BUCKET", QUARANTINE_BUCKET)
    monkeypatch.delenv("LOCAL_TEST", raising=False)

    with mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        for bucket in (UPLOAD_BUCKET, QUARANTINE_BUCKET):
            s3.create_bucket(
                Bucket=bucket,
                CreateBucketConfiguration={"LocationConstraint": "ap-south-1"},
            )

        dynamodb = boto3.resource("dynamodb", region_name="ap-south-1")
        dynamodb.create_table(
            TableName="docs",
            KeySchema=[
                {"AttributeName": "tenant_id", "KeyType": "HASH"},
                {"AttributeName": "object_key", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "tenant_id", "AttributeType": "S"},
                {"AttributeName": "object_key", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        dynamodb.create_table(
            TableName="audit",
            KeySchema=[
                {"AttributeName": "tenant_id", "KeyType": "HASH"},
                {"AttributeName": "event_id", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "tenant_id", "AttributeType": "S"},
                {"AttributeName": "event_id", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        if str(SCANNER_DIR) not in sys.path:
            sys.path.insert(0, str(SCANNER_DIR))

        import app

        importlib.reload(app)  # re-run the module so it builds clients inside moto

        # Windows has no /tmp, so give each test its own scratch file
        app.TEMP_FILE = str(tmp_path / "scan-target")

        yield app


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

class FakeContext:
    aws_request_id = "req-1"


def fake_clamscan(code, out="", on_call=None):
    """Stands in for subprocess.run so the test chooses ClamAV's exit code."""

    def run(*args, **kwargs):
        if on_call:
            on_call()
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")

    return run


def make_event(key, size, message_id="msg-1"):
    """An SQS event shaped like the real one: SQS record -> S3 event body."""
    s3_event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": UPLOAD_BUCKET},
                    "object": {"key": key, "size": size},
                }
            }
        ]
    }
    return {"Records": [{"messageId": message_id, "body": json.dumps(s3_event)}]}


def put_upload(scanner, key, body=b"hello"):
    scanner.s3.put_object(Bucket=UPLOAD_BUCKET, Key=key, Body=body)


def object_exists(scanner, bucket, key):
    try:
        scanner.s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError:
        return False


def get_document(scanner, key, tenant="tenant-a"):
    return scanner.table.get_item(
        Key={"tenant_id": tenant, "object_key": key}
    ).get("Item")


def audit_items(scanner, tenant="tenant-a"):
    return scanner.audit_table.query(
        KeyConditionExpression=Key("tenant_id").eq(tenant)
    )["Items"]


def audit_events(scanner, tenant="tenant-a"):
    return {item["event"] for item in audit_items(scanner, tenant)}


def all_documents(scanner):
    return scanner.table.scan()["Items"]


# --------------------------------------------------------------------------
# parse_signature
# --------------------------------------------------------------------------

def test_parse_signature(scanner):
    assert scanner.parse_signature("test.txt: Eicar-Test-Signature FOUND") == "Eicar-Test-Signature"


def test_parse_signature_no_match(scanner):
    assert scanner.parse_signature("test.txt: OK") is None


# --------------------------------------------------------------------------
# scan(): exit codes, fail closed, temp file cleanup
# --------------------------------------------------------------------------

def test_scan_clean(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/clean.txt")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(0))

    assert scanner.scan(UPLOAD_BUCKET, "tenant-a/clean.txt") == ("CLEAN", None)


def test_scan_infected(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/infected.txt")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(1, EICAR_OUTPUT))

    status, signature = scanner.scan(UPLOAD_BUCKET, "tenant-a/infected.txt")

    assert status == "INFECTED"
    assert signature == "Eicar-Test-Signature"


@pytest.mark.parametrize("code", [2, 3, 127])
def test_scan_unexpected_exit_codes_raise(scanner, monkeypatch, code):
    # Fail closed: only exit 0 is clean, only exit 1 is infected, anything else is an error
    put_upload(scanner, "tenant-a/f.txt")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(code))

    with pytest.raises(RuntimeError, match=f"exit={code}"):
        scanner.scan(UPLOAD_BUCKET, "tenant-a/f.txt")


def test_scan_timeout_raises_and_cleans_up(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/f.txt")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="clamscan", timeout=100)

    monkeypatch.setattr(scanner.subprocess, "run", timeout)

    with pytest.raises(subprocess.TimeoutExpired):
        scanner.scan(UPLOAD_BUCKET, "tenant-a/f.txt")

    assert not os.path.exists(scanner.TEMP_FILE)


def test_temp_file_removed_after_clean_scan(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/f.txt")
    existed_during_scan = []
    monkeypatch.setattr(
        scanner.subprocess,
        "run",
        fake_clamscan(0, on_call=lambda: existed_during_scan.append(os.path.exists(scanner.TEMP_FILE))),
    )

    scanner.scan(UPLOAD_BUCKET, "tenant-a/f.txt")

    assert existed_during_scan == [True]          # the file really was there during the scan
    assert not os.path.exists(scanner.TEMP_FILE)  # and it is gone afterwards


def test_temp_file_removed_after_failed_scan(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/f.txt")
    existed_during_scan = []
    monkeypatch.setattr(
        scanner.subprocess,
        "run",
        fake_clamscan(2, on_call=lambda: existed_during_scan.append(os.path.exists(scanner.TEMP_FILE))),
    )

    with pytest.raises(RuntimeError):
        scanner.scan(UPLOAD_BUCKET, "tenant-a/f.txt")

    assert existed_during_scan == [True]
    assert not os.path.exists(scanner.TEMP_FILE)  # the finally block ran even on failure


# --------------------------------------------------------------------------
# lambda_handler(): records written for each outcome
# --------------------------------------------------------------------------

def test_handler_clean(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/clean.txt")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(0))

    scanner.lambda_handler(make_event("tenant-a/clean.txt", 5), FakeContext())

    doc = get_document(scanner, "tenant-a/clean.txt")
    assert doc["status"] == "CLEAN"
    assert doc["signature"] is None
    assert "scan_status" not in doc  # the retired attribute name must never come back

    assert audit_events(scanner) == {"SCAN_CLEAN"}
    entry = audit_items(scanner)[0]
    assert entry["sqs_message_id"] == "msg-1"
    assert entry["request_id"] == "req-1"
    assert entry["object_key"] == "tenant-a/clean.txt"

    # A clean file stays where it is and nothing is quarantined
    assert object_exists(scanner, UPLOAD_BUCKET, "tenant-a/clean.txt")
    assert scanner.s3.list_objects_v2(Bucket=QUARANTINE_BUCKET)["KeyCount"] == 0


def test_handler_infected(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/infected.txt", b"infected")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(1, EICAR_OUTPUT))

    scanner.lambda_handler(make_event("tenant-a/infected.txt", 8), FakeContext())

    doc = get_document(scanner, "tenant-a/infected.txt")
    assert doc["status"] == "INFECTED"
    assert doc["signature"] == "Eicar-Test-Signature"

    assert audit_events(scanner) == {"SCAN_INFECTED", "QUARANTINED"}

    # Moved, not copied: gone from uploads, present in quarantine with the same content
    assert not object_exists(scanner, UPLOAD_BUCKET, "tenant-a/infected.txt")
    body = scanner.s3.get_object(Bucket=QUARANTINE_BUCKET, Key="tenant-a/infected.txt")["Body"].read()
    assert body == b"infected"


def test_handler_scan_error_writes_nothing(scanner, monkeypatch):
    # Fail closed at the handler level: a scan error must never leave a CLEAN record
    put_upload(scanner, "tenant-a/f.txt")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(2))

    with pytest.raises(RuntimeError):
        scanner.lambda_handler(make_event("tenant-a/f.txt", 5), FakeContext())

    assert all_documents(scanner) == []
    assert audit_items(scanner) == []
    assert object_exists(scanner, UPLOAD_BUCKET, "tenant-a/f.txt")


def test_oversized_file(scanner, monkeypatch):
    called = []
    monkeypatch.setattr(scanner.subprocess, "run", lambda *a, **k: called.append(True))

    scanner.lambda_handler(make_event("tenant-a/large.bin", 51 * 1024 * 1024), FakeContext())

    assert called == []  # ClamAV was never started
    assert get_document(scanner, "tenant-a/large.bin")["status"] == "REJECTED_TOO_LARGE"
    assert audit_events(scanner) == {"REJECTED_TOO_LARGE"}


def test_size_exactly_at_limit_is_scanned(scanner, monkeypatch):
    # The limit is "over 50 MB", so exactly 50 MB is still scanned
    put_upload(scanner, "tenant-a/edge.bin")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(0))

    scanner.lambda_handler(make_event("tenant-a/edge.bin", scanner.MAX_FILE_SIZE), FakeContext())

    assert get_document(scanner, "tenant-a/edge.bin")["status"] == "CLEAN"


def test_missing_size_raises(scanner):
    with pytest.raises(ValueError, match="Missing object size"):
        scanner.lambda_handler(make_event("tenant-a/f.txt", None), FakeContext())

    assert all_documents(scanner) == []


def test_non_upload_message_skipped(scanner):
    # S3 sends a test event like this when a notification is created
    body = {"Service": "Amazon S3", "Event": "s3:TestEvent"}
    event = {"Records": [{"messageId": "msg-1", "body": json.dumps(body)}]}

    scanner.lambda_handler(event, FakeContext())

    assert all_documents(scanner) == []
    assert audit_items(scanner) == []


def test_invalid_json_raises(scanner):
    # The poison message from the dead-letter queue test
    event = {"Records": [{"messageId": "msg-1", "body": "this is not json"}]}

    with pytest.raises(json.JSONDecodeError):
        scanner.lambda_handler(event, FakeContext())

    assert all_documents(scanner) == []


# --------------------------------------------------------------------------
# Quarantine ordering: copy first, delete last
# --------------------------------------------------------------------------

def test_quarantine_failure_keeps_original(scanner, monkeypatch):
    put_upload(scanner, "tenant-a/infected.txt", b"infected")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(1, EICAR_OUTPUT))
    # app.py copied the env var into this variable at import, so patch the variable
    monkeypatch.setattr(scanner, "QUARANTINE_BUCKET", "bucket-does-not-exist")

    with pytest.raises(ClientError):
        scanner.lambda_handler(make_event("tenant-a/infected.txt", 8), FakeContext())

    # The original must still exist, otherwise the infected file would be lost unrecorded
    body = scanner.s3.get_object(Bucket=UPLOAD_BUCKET, Key="tenant-a/infected.txt")["Body"].read()
    assert body == b"infected"

    # The scan was recorded, the quarantine was not
    events = audit_events(scanner)
    assert "SCAN_INFECTED" in events
    assert "QUARANTINED" not in events


def test_retry_after_failed_quarantine_succeeds(scanner, monkeypatch):
    # Because the original survives a failed quarantine, SQS can retry and finish the job
    put_upload(scanner, "tenant-a/infected.txt", b"infected")
    monkeypatch.setattr(scanner.subprocess, "run", fake_clamscan(1, EICAR_OUTPUT))
    good_bucket = scanner.QUARANTINE_BUCKET

    monkeypatch.setattr(scanner, "QUARANTINE_BUCKET", "bucket-does-not-exist")
    with pytest.raises(ClientError):
        scanner.lambda_handler(make_event("tenant-a/infected.txt", 8), FakeContext())

    monkeypatch.setattr(scanner, "QUARANTINE_BUCKET", good_bucket)  # the problem is fixed
    scanner.lambda_handler(make_event("tenant-a/infected.txt", 8), FakeContext())

    assert not object_exists(scanner, UPLOAD_BUCKET, "tenant-a/infected.txt")
    assert object_exists(scanner, QUARANTINE_BUCKET, "tenant-a/infected.txt")
    assert "QUARANTINED" in audit_events(scanner)
