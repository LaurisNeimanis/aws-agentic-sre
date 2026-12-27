#!/usr/bin/env python3
"""Check that every action of the narrowed Ops Agent read policy appears in the AWS-managed AIDevOpsAgentAccessPolicy.

AWS documents that policy as the supported permission set for the Agent Space role. The project narrows its resources and
drops services, but may not add an action AWS has not listed. Needs read-only IAM access (iam:GetPolicy and iam:GetPolicyVersion).
Usage: python3 -I check-ops-agent-policy.py [--profile NAME]
"""
import fnmatch
import json
import pathlib
import subprocess
import sys

POLICY = pathlib.Path(__file__).with_name("ops-agent-read-policy.json")
ARN = "arn:aws:iam::aws:policy/AIDevOpsAgentAccessPolicy"


def aws(*args):
    extra = sys.argv[1:]
    out = subprocess.run(["aws", *args, *extra, "--output", "json"], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def actions(doc):
    for statement in doc["Statement"]:
        if statement["Effect"] == "Allow":
            value = statement["Action"]
            yield from [value] if isinstance(value, str) else value


def main():
    meta = aws("iam", "get-policy", "--policy-arn", ARN)["Policy"]
    managed = set(actions(aws("iam", "get-policy-version", "--policy-arn", ARN, "--version-id", meta["DefaultVersionId"])["PolicyVersion"]["Document"]))
    patterns = [a for a in managed if "*" in a]
    missing = [a for a in actions(json.loads(POLICY.read_text())) if a not in managed and not any(fnmatch.fnmatch(a, p) for p in patterns)]
    print(f"AIDevOpsAgentAccessPolicy {meta['DefaultVersionId']} updated {meta['UpdateDate']}")
    if missing:
        print("Not in the AWS-managed policy:", *missing, sep="\n  ")
        return 1
    print("OK: every action is listed by AWS.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
