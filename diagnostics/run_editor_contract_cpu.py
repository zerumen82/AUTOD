"""Explicit CPU-only contract harness: reject accidental backend HTTP."""
import os
import runpy
import sys

os.environ["CUDA_VISIBLE_DEVICES"]="-1"
os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
import requests  # noqa: E402


def deny_http(*_args,**_kwargs):
    raise AssertionError("CPU contract forbids HTTP; inject an explicit test double")


if __name__ == "__main__":
    script=sys.argv[1]
    sys.argv=sys.argv[1:]
    requests.sessions.Session.request=deny_http
    runpy.run_path(script,run_name="__main__")
