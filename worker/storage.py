"""MinIO (S3-compatible) client helper. Full-resolution vs. preview quality
tiers (design doc §5, §7) land in Phase 7's pipeline — this is just the
client + bucket name for now."""

import os

import boto3

BUCKET = os.environ.get("MINIO_BUCKET", "scraped-assets")


def get_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=f"http://{os.environ['MINIO_ENDPOINT']}",
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
    )
