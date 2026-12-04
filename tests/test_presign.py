"""Tests for src/presign/lambda_function.py

moto does not enforce IAM, so sts is replaced with a fake and we assert on
the arguments the handler passed to assume_role (especially the session policy).
"""
import importlib.util
import json
import logging
import pathlib
import sys
from urllib.parse import urlparse

import pytest
from botocore.exceptions import ClientError

HANDLER_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "src" / "presign" / "lambda_function.py"
)

BUCKET = "test-bucket"
ROLE_ARN = "arn:aws:iam::123456789012:role/test-upload-role"
FAKE_SESSION_TOKEN = "FAKE-SESSION-TOKEN-VALUE"


class FakeSTS:
    """Records assume_role calls and returns fake temporary credentials."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def assume_role(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {
            "Credentials": {
                "AccessKeyId": "ASIAFAKEKEYID",
                "SecretAccessKey": "fake-secret-access-key",
                "SessionToken": FAKE_SESSION_TOKEN,
                "Expiration": "2099-01-01T00:00:00Z",
            }
        }


@pytest.fixture
def handler(monkeypatch):
    """Load the handler fresh, with env vars set BEFORE import."""
    monkeypatch.setenv("BUCKET_NAME", BUCKET)
    monkeypatch.setenv("UPLOAD_ROLE_ARN", ROLE_ARN)
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")

    spec = importlib.util.spec_from_file_location("presign_handler", HANDLER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["presign_handler"] = module
    spec.loader.exec_module(module)

    fake = FakeSTS()
    monkeypatch.setattr(module, "sts", fake)
    module.fake_sts = fake  # convenient access in tests
    return module


def call(handler, tenant_id="tenant-a", filename="hello.txt", **overrides):
    event = {"tenant_id": tenant_id, "filename": filename}
    event.update(overrides)
    return handler.lambda_handler(event, None)


# ---------- tenant validation ----------

@pytest.mark.parametrize("bad_tenant", ["tenant-c", "", "TENANT-A", None, 123, ["tenant-a"]])
def test_invalid_tenant_rejected(handler, bad_tenant):
    result = call(handler, tenant_id=bad_tenant)
    assert result["statusCode"] == 400
    assert json.loads(result["body"]) == {"error": "Invalid tenant"}
    assert handler.fake_sts.calls == []  # never reached STS


def test_missing_tenant_rejected(handler):
    result = handler.lambda_handler({"filename": "hello.txt"}, None)
    assert result["statusCode"] == 400
    assert handler.fake_sts.calls == []


# ---------- filename validation ----------

@pytest.mark.parametrize(
    "bad_filename",
    [
        "../tenant-b/x",
        "a/b.txt",
        "a\\b.txt",
        "..",
        ".hidden",
        "",
        "   ",
        "x" * 101,
        None,
        123,
    ],
)
def test_invalid_filename_rejected(handler, bad_filename):
    result = call(handler, filename=bad_filename)
    assert result["statusCode"] == 400
    assert json.loads(result["body"]) == {"error": "Invalid filename"}
    assert handler.fake_sts.calls == []


def test_missing_filename_rejected(handler):
    result = handler.lambda_handler({"tenant_id": "tenant-a"}, None)
    assert result["statusCode"] == 400
    assert handler.fake_sts.calls == []


# ---------- valid request ----------

def test_valid_request_returns_regional_url(handler):
    result = call(handler)
    assert result["statusCode"] == 200

    url = json.loads(result["body"])["upload_url"]
    parsed = urlparse(url)

    # Regression test: global endpoint caused a TemporaryRedirect
    assert parsed.hostname == f"{BUCKET}.s3.ap-south-1.amazonaws.com"
    assert parsed.path == "/tenant-a/hello.txt"
    assert "X-Amz-Expires=60" in url
    assert "X-Amz-Signature=" in url


def test_filename_is_stripped_of_whitespace(handler):
    result = call(handler, filename="  report.pdf  ")
    assert result["statusCode"] == 200
    url = json.loads(result["body"])["upload_url"]
    assert urlparse(url).path == "/tenant-a/report.pdf"


# ---------- session policy ----------

@pytest.mark.parametrize("tenant", ["tenant-a", "tenant-b"])
def test_session_policy_scoped_to_one_tenant(handler, tenant):
    call(handler, tenant_id=tenant)

    assert len(handler.fake_sts.calls) == 1
    kwargs = handler.fake_sts.calls[0]
    assert kwargs["RoleArn"] == ROLE_ARN

    policy = json.loads(kwargs["Policy"])
    assert len(policy["Statement"]) == 1
    stmt = policy["Statement"][0]
    assert stmt["Effect"] == "Allow"
    assert stmt["Action"] == "s3:PutObject"
    assert stmt["Resource"] == f"arn:aws:s3:::{BUCKET}/{tenant}/*"

    # Must not leak access to other tenants or the whole bucket
    other = "tenant-b" if tenant == "tenant-a" else "tenant-a"
    assert other not in kwargs["Policy"]
    assert stmt["Resource"] != f"arn:aws:s3:::{BUCKET}/*"


# ---------- failure handling ----------

def test_assume_role_failure_returns_clean_500(handler):
    handler.fake_sts.error = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "secret internal detail"}},
        "AssumeRole",
    )
    result = call(handler)

    assert result["statusCode"] == 500
    body = result["body"]
    assert json.loads(body) == {"error": "Could not create upload URL"}
    assert "AccessDenied" not in body
    assert "secret internal detail" not in body
    assert ROLE_ARN not in body


# ---------- logging hygiene ----------

def test_url_and_credentials_never_logged(handler, caplog):
    caplog.set_level(logging.INFO)
    result = call(handler)
    url = json.loads(result["body"])["upload_url"]

    # Only look at what our own code logged, not library internals
    ours = "\n".join(
        r.getMessage()
        for r in caplog.records
        if not r.name.startswith(("botocore", "boto3", "urllib3"))
    )

    assert ours  # sanity check: the handler did log something
    assert url not in ours
    assert "X-Amz-Signature" not in ours
    assert FAKE_SESSION_TOKEN not in ours
    assert "fake-secret-access-key" not in ours