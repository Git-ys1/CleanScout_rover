"""Explicit single launch of the V-owned readonly sidecar; never touches navigation."""
import argparse,getpass,json,os,secrets,shlex,sys,time
from pathlib import Path
from urllib import request
import paramiko

p=argparse.ArgumentParser();p.add_argument('--host',required=True);p.add_argument('--pc',required=True);p.add_argument('--port',type=int,default=3015);args=p.parse_args()
password=os.environ.get('CLEANSCOUT_BOARD_PASSWORD') or getpass.getpass('香橙派 SSH 密码：')
admin_password=os.environ.get('WORKBENCH_ADMIN_PASSWORD') or getpass.getpass('本机工作台 admin 密码：')
def api(route,body,auth=None):
    req=request.Request('http://127.0.0.1:3013/api/'+route,data=json.dumps(body).encode(),headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+auth} if auth else {})})
    with request.urlopen(req,timeout=10) as r:return json.load(r)['data']
c=paramiko.SSHClient()
c.load_system_host_keys(str(Path.home()/'.ssh'/'known_hosts'))
c.connect(args.host,username='orangepi',password=password,look_for_keys=False,allow_agent=False,timeout=6,auth_timeout=6)
try:
    def run(command):
        _,out,err=c.exec_command(command,timeout=15);text=out.read().decode();code=out.channel.recv_exit_status()
        if code:raise RuntimeError('Remote prerequisite failed, exit '+str(code))
        return text
    name=run('hostname').strip()
    if name!='orangepi5max':raise RuntimeError('Unexpected target host')
    nodes=run("bash -lc 'source /opt/ros/noetic/setup.bash; rosnode list'")
    if '/edge_lan_readonly' in nodes:raise RuntimeError('Readonly relay already running; not replacing it')
    if '/move_base' not in nodes:raise RuntimeError('Existing navigation not present')
    run("python3 -c "+shlex.quote("import socket;s=socket.create_connection(("+repr(args.pc)+","+str(args.port)+"),4);s.close()"))
    root='/home/orangepi/cleanscout_vline/edge'
    run('mkdir -p '+shlex.quote(root))
    sftp=c.open_sftp()
    sftp.put(str(Path(__file__).resolve().parents[1]/'tools'/'edge-readonly-stdin.py'),root+'/edge-readonly-stdin.py');sftp.close()
    auth=api('auth/login',{'username':'admin','password':admin_password})['token']
    device='rover-vline-'+str(int(time.time()));token=secrets.token_urlsafe(30)
    api('navigation/edge-devices',{'deviceId':device,'token':token},auth)
    bootstrap="""import json,os,subprocess,sys
v=json.load(sys.stdin)
folder='/home/orangepi/cleanscout_vline/edge'
os.umask(0o077)
with open(folder+'/readonly.log','ab') as log:
    child=subprocess.Popen(['python3','-u',folder+'/edge-readonly-stdin.py','--workspace','/home/orangepi/cleanscout_rover','--device',v['device'],'--url',v['url']],stdin=subprocess.PIPE,stdout=log,stderr=log,start_new_session=True)
    child.stdin.write((v['token']+'\\n').encode());child.stdin.close()
    with open(folder+'/readonly.pid','w') as f:f.write(str(child.pid))
print('Read-only sidecar started, PID',child.pid)
"""
    command='source /home/orangepi/cleanscout_rover/use_cleanscout_local.sh >/dev/null; python3 -c '+shlex.quote(bootstrap)
    stdin,out,err=c.exec_command('bash -lc '+shlex.quote(command),timeout=15)
    stdin.write(json.dumps({'device':device,'token':token,'url':'ws://{}:{}/edge/ros'.format(args.pc,args.port)}));stdin.channel.shutdown_write()
    result=out.read().decode();code=out.channel.recv_exit_status()
    if code:raise RuntimeError('Sidecar launch failed, exit '+str(code))
    print(result.strip());print('Device:',device);print('Navigation processes were not stopped or restarted.')
finally:c.close()
