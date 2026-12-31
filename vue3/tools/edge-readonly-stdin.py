#!/usr/bin/env python3
"""V-owned launcher for C's unchanged read-only relay. Token arrives once on stdin.

No credential files are read or replaced. No ROS launch parameters contain tokens.
The existing C relay still owns ROS subscriptions, validation and readonly behavior.
"""
import argparse
import importlib.util
from pathlib import Path
import re
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--workspace',required=True)
parser.add_argument('--device',required=True)
parser.add_argument('--url',required=True)
args=parser.parse_args()
root=Path(args.workspace).resolve()
source=root/'src/csrpi_edge_relay/scripts/lan_readonly.py'
if not source.is_file() or source.is_symlink(): raise SystemExit('Relay source unavailable')
spec=importlib.util.spec_from_file_location('cleanscout_c_readonly',str(source))
relay=importlib.util.module_from_spec(spec);spec.loader.exec_module(relay)
relay.check_client();relay.endpoint(args.url)
if not re.fullmatch('[a-zA-Z0-9_.-]{1,64}',args.device):raise SystemExit('Invalid device')
token=sys.stdin.readline(1025).strip()
if not 24<=len(token)<=72 or not token.isprintable():raise SystemExit('Invalid provisioning input')
sys.stdin.close()
# Substitute only credential acquisition. Endpoint, version and readonly checks remain.
relay.config=lambda:(args.device,args.url,token)
sys.argv=[str(source)]
raise SystemExit(relay.main())
