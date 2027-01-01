"""C/V catalog v1. Never translate user input to a shell command or ROS topic."""
import math
import re

VERSION = 1
IDENT = dict(type='string', pattern='^[A-Za-z0-9_.:-]{1,80}$')
MAP = dict(type='string', pattern='^[0-9a-f]{64}$')
NUMBER = dict(type='number', minimum=-1e6, maximum=1e6, description='米，必须在当前地图有效净空内')
POSE = dict(mapId=MAP, frameId={'const':'map'}, x=NUMBER, y=NUMBER,
            yaw=dict(type='number', minimum=-math.pi, maximum=math.pi, description='弧度，逆时针为正'))
COV = dict(type='array', items=dict(type='number', minimum=.0001, maximum=1),
           minItems=3, maxItems=3, default=[.25,.25,math.radians(15)**2],
           description='x、y、yaw 方差，单位 m²、m²、rad²，其他项为零')
TARGET = dict(targetRequestId=IDENT)
FIELDS = {
    'get_state': ('状态与定位条件', {}),
    'list_points': ('当前地图上的 A/B', {}),
    'set_initial_pose': ('仅静止时设置初始位姿', dict(POSE, covariance=COV)),
    'send_goal': ('前往地图坐标', POSE),
    'go_to_point': ('前往命名点', dict(mapId=MAP, name={'enum':['A','B']})),
    'roundtrip': ('从 A 出发，停靠 B 后返回 A', dict(mapId=MAP, rounds={'const':1})),
    'cancel': ('请求取消指定任务并另行确认停稳', TARGET),
    'get_request': ('查询本人任务', TARGET),
}
READS = ('get_state','list_points','get_request')
PHASES = ['accepted','rejected','running','succeeded','failed','canceled','unknown']


def schema(props, optional=()):
    return dict(type='object', properties=props, additionalProperties=False,
                required=[k for k in props if k not in optional])


def catalog(readonly, ready, map_id, points, enabled=False):
    result = []
    for name, (label, props) in FIELDS.items():
        write = name not in READS
        if name=='roundtrip':
            reason='LOCAL_ONLY'
        elif enabled and name in ('get_request','cancel'):
            reason=''
        elif enabled and write:
            reason = ('NAV_MAP_UNAVAILABLE' if not map_id else
                      'NAV_TF_UNAVAILABLE' if not ready and name!='set_initial_pose' else '')
        elif write:
            reason = 'READ_ONLY' if readonly else 'GUARD_NOT_BOUND'
        elif name == 'get_request':
            reason = 'NO_COMMAND_SESSION'
        elif not map_id and name == 'list_points':
            reason = 'NAV_MAP_UNAVAILABLE'
        else:
            reason = ''
        fields = dict(op={'const':'control_result'}, controlVersion={'const':VERSION},
                      deviceId=IDENT, streamId=IDENT,
                      status={'enum':PHASES}, code={'type':'string'}, message={'type':'string'},
                      requestId=IDENT, seq=dict(type='integer',minimum=1), goalId={'type':['string','null']},
                      stopped={'type':['boolean','null']}, data={'type':'object'})
        result.append(dict(command='navigation.'+name, commandVersion=1, label=label,
            transport='nav_catalog' if name in ('get_state','list_points') else 'control_request',
            argsSchema=schema(props, ('covariance',)), resultSchema=schema(fields),
            requiredRole='admin' if write else 'viewer', mutates=write, available=not reason,
            unavailableReason=reason or None, timeoutMs=120000 if name=='roundtrip' else 50000 if write else 3000,
            cancel='targetRequestId' if name in ('roundtrip','send_goal','go_to_point') else None,
            prerequisites=['authorized','lease','map','tf','idle'] if write and name!='cancel'
                          else ['authorized','lease','owner'] if write else ['authorized']))
    return dict(catalogVersion=VERSION, commands=result, mapId=map_id, tfReady=ready,
                validPoints=[p['name'] for p in points if p['valid']])


def validate_args(name, args, map_id):
    if name not in FIELDS or not isinstance(args, dict):
        raise ValueError('INVALID_COMMAND')
    props = FIELDS[name][1]
    if set(args)-set(props) or set(props)-set(args)-{'covariance'}:
        raise ValueError('INVALID_ARGS')
    for key,value in args.items():
        rule = props[key]
        if 'pattern' in rule and (not isinstance(value,str) or not re.fullmatch(rule['pattern'],value)):
            raise ValueError('INVALID_ID')
        if 'const' in rule and (type(value)!=type(rule['const']) or value!=rule['const']):
            raise ValueError('INVALID_ARGS')
        if 'enum' in rule and value not in rule['enum']:
            raise ValueError('INVALID_ARGS')
        if rule.get('type')=='array':
            if not isinstance(value,list) or len(value)!=3:
                raise ValueError('INVALID_COVARIANCE')
            values, rule = value, rule['items']
        else:
            values = [value]
        if rule.get('type')=='number':
            for v in values:
                if type(v) not in (int,float) or not rule.get('minimum',-1e6)<=v<=rule.get('maximum',1e6):
                    raise ValueError('INVALID_NUMBER')
    if 'mapId' in props and args['mapId']!=map_id:
        raise ValueError('MAP_CHANGED')
