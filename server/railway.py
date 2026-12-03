"""Read-only TAGO timetables and exact station identification."""
from datetime import date, datetime
import http.client
import json
import os
import re
from urllib.parse import urlencode

from tls_context import client_tls_context

SOURCE = 'https://www.data.go.kr/data/15098552/openapi.do'
API_HOST = 'apis.data.go.kr'
API_PATH = '/1613000/TrainInfo/GetStrtpntAlocFndTrainInfo'
STATION_PATH = '/1613000/TrainInfo/GetCtyAcctoTrainSttnList'
STATIONS = ('서울', '대전', '동대구', '부산')
KNOWN_STATION_IDS = {'서울':'NAT010000','부산':'NAT014445'}
STATION_CITIES = {'대전':25,'동대구':22}
NO_KEY = ('needs_user', None, '맥에서 TAGO 열차정보 연결을 설정한 뒤 이어주세요.')
UNAVAILABLE = ('failed', None, '공식 시간표에서 날짜와 경로를 확인할 수 없습니다.')
CANCELLED = ('failed', None, '작업이 중단됐습니다.')
MAX_RECORDS = 500
MAX_BYTES = 1_000_000


def _get_tago(path, key, parameters):
    query = urlencode({'serviceKey':key, '_type':'json', 'pageNo':1,'numOfRows':MAX_RECORDS, **parameters})
    client = http.client.HTTPSConnection(API_HOST, timeout=8, context=client_tls_context())
    try:
        client.request('GET', path+'?'+query, headers={'Accept':'application/json'})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError('unverified timetable')
        payload = response.read(MAX_BYTES+1)
        if len(payload)>MAX_BYTES:
            raise ValueError('unexpected size')
        return json.loads(payload)['response']
    finally:
        client.close()


def station_id(name, key):
    if name in KNOWN_STATION_IDS:
        return KNOWN_STATION_IDS[name]
    response = _get_tago(STATION_PATH, key, {'cityCode': STATION_CITIES[name]})
    matches = [row['nodeid'] for row in _rows(response) if row['nodename'] in (name, name+'역')]
    if len(matches) != 1 or not re.fullmatch(r'NAT[A-Z0-9]{5,9}', matches[0]):
        raise ValueError('unverified station')
    return matches[0]


def fetch_page(day, key, origin='서울', destination='부산'):
    return _get_tago(API_PATH, key, {'depPlaceId': station_id(origin,key),
                                     'arrPlaceId': station_id(destination,key),
                                     'depPlandTime': day.strftime('%Y%m%d')})


def _page_integer(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'[0-9]+', value):
        return int(value)
    raise ValueError('invalid pagination number')


def _rows(response):
    if response['header']['resultCode'] != '00':
        raise ValueError('upstream rejected')
    body = response['body']
    count = _page_integer(body['totalCount'])
    page = _page_integer(body.get('pageNo', 1))
    capacity = _page_integer(body.get('numOfRows', MAX_RECORDS))
    if page != 1 or capacity < 1 or count > min(capacity, MAX_RECORDS):
        raise ValueError('incomplete page')
    group = body.get('items')
    if count == 0 and group in (None, '', [], {}):
        rows = []
    elif isinstance(group, dict) and 'item' in group:
        rows = group['item']
        if isinstance(rows,dict):
            rows = [rows]
    else:
        raise ValueError('invalid timetable items')
    if not isinstance(rows,list) or count!=len(rows):
        raise ValueError('incomplete page')
    return rows


def _journeys(day, response, origin='서울', destination='부산'):
    for row in _rows(response):
        if (row['depplacename'] not in (origin,origin+'역') or
                row['arrplacename'] not in (destination,destination+'역')):
            raise ValueError('unexpected route')
        raw_dep,raw_arr=str(row['depplandtime']),str(row['arrplandtime'])
        if not all(re.fullmatch(r'[0-9]{14}',v) for v in (raw_dep,raw_arr)):
            raise ValueError('unexpected time')
        dep=datetime.strptime(raw_dep,'%Y%m%d%H%M%S')
        arr=datetime.strptime(raw_arr,'%Y%m%d%H%M%S')
        if dep.date()!=day or dep>=arr:
            raise ValueError('unexpected date')
        yield row, dep, arr


def train_options(day, start, end, response, origin='서울', destination='부산'):
    seen = {}
    for row, dep, arr in _journeys(day, response, origin, destination):
        minute = dep.hour * 60 + dep.minute
        if not start <= minute <= end:
            continue
        number = str(row.get('trainno', ''))
        if not re.fullmatch(r'[0-9]{1,6}', number) or not int(number):
            raise ValueError('missing train identity')
        raw_grade = row.get('traingradename')
        grade = raw_grade.strip() if isinstance(raw_grade, str) else ''
        if not grade or len(grade) > 64 or not raw_grade.isprintable():
            grade = '열차 종류 미확인'
        train = {'grade': grade, 'number': number, 'departure': dep.strftime('%H:%M'),
                 'arrival': arr.strftime('%H:%M'), 'arrival_day': arr.date().isoformat()}
        identity = int(number)
        if identity in seen and seen[identity] != train:
            raise ValueError('ambiguous train identity')
        seen[identity] = train
    return sorted(seen.values(), key=lambda train: (train['departure'], int(train['number'])))


def timetable(day, response):
    times = {(dep, arr) for _, dep, arr in _journeys(day, response) if 6 <= dep.hour < 12}
    lines=[day.isoformat()+' 서울 → 부산 · 오전 6–12시 시간표']
    for dep,arr in sorted(times)[:5]:
        lines.append(dep.strftime('%H:%M')+' 출발 · '+arr.strftime('%H:%M')+' 도착')
    if not times:
        lines.append('해당 시간대 운행 0건')
    lines.extend(['국토교통부 TAGO · 좌석 잔여 여부 별도 확인',SOURCE])
    return '\n'.join(lines)


def is_rail_outcome(task,state,result,detail):
    if (state,result,detail) in (NO_KEY,UNAVAILABLE,CANCELLED):
        return True
    if state!='succeeded' or not isinstance(result,str) or detail is not None:
        return False
    lines=result.splitlines()
    if not (4<=len(lines)<=8 and lines[0]==task['place']+' 서울 → 부산 · 오전 6–12시 시간표'
            and lines[-2:]==['국토교통부 TAGO · 좌석 잔여 여부 별도 확인',SOURCE]):
        return False
    values=lines[1:-2]
    if values==['해당 시간대 운행 0건']:
        return True
    pattern=r'(?:0[6-9]|1[01]):[0-5][0-9] 출발 · (?:[01][0-9]|2[0-3]):[0-5][0-9] 도착'
    return all(re.fullmatch(pattern,v) for v in values)


def execute_rail(task,is_current):
    if not is_current():
        return CANCELLED
    key=os.environ.get('POBI_TAGO_SERVICE_KEY')
    if not key:
        return NO_KEY
    try:
        day=date.fromisoformat(task['place'])
        result=timetable(day,fetch_page(day,key))
        return ('succeeded',result,None) if is_current() else CANCELLED
    except (OSError,http.client.HTTPException,ValueError,KeyError,TypeError,OverflowError):
        return UNAVAILABLE
