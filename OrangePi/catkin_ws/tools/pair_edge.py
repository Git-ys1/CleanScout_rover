#!/usr/bin/env python3
"""One-time local enrollment, no network traffic and no motion commands."""
from getpass import getpass
from pathlib import Path
import json
import os
import re
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/csrpi_edge_relay/scripts'))
from lan_readonly import endpoint,check_client


def pair(root,device,host,token,key):
    url='ws://'+host+':3015/edge/ros'
    endpoint(url)
    if not re.fullmatch('[a-zA-Z0-9_.-]{1,64}',device):
        raise ValueError('设备 ID 不合法')
    if not 24<=len(token)<=1024 or not token.isprintable() or token.strip()!=token:
        raise ValueError('设备凭据长度或格式不正确')
    if key and (not re.fullmatch('[0-9a-f]{64}',key) or key==token.lower()):
        raise ValueError('控制密钥须独立且为 64 位小写十六进制')
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.stat().st_uid!=os.getuid() or root.stat().st_mode & 0o022:
        raise ValueError('配置目录权限不安全')
    files={'edge.token':token,'edge.json':json.dumps(dict(deviceId=device,url=url))}
    if key:
        files['edge.control']=key
    if any(os.path.lexists(root/name) for name in ('edge.json','edge.token','edge.control')):
        raise ValueError('已有配对文件，不自动覆盖；轮换时先撤销旧授权并备份配置')
    with tempfile.TemporaryDirectory(dir=root) as td:
        for name,value in files.items():
            p=Path(td)/name
            with os.fdopen(os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as stream:
                stream.write(value)
        # config() only reads credentials after edge.json becomes visible.
        for name in sorted(files,key=lambda n:n=='edge.json'):
            os.link(Path(td)/name,root/name)


if __name__=='__main__':
    if len(sys.argv)!=1 or not sys.stdin.isatty():
        sys.exit('仅在香橙派交互终端运行，不接受命令行凭据')
    try:
        check_client()
        pair(Path.home()/'.config'/'cleanscout',input('设备 ID: ').strip(),
             input('PC 私网 IPv4: ').strip(),getpass('设备凭据（隐藏）: '),
             getpass('独立控制密钥（隐藏；留空仅配只读）: '))
        print('配置已保存；尚未验证服务端连接。')
    except (OSError,ValueError) as exc:
        sys.exit('配对未完成：'+str(exc))
