"""选品补全：从抖音短链解析商品信息（标题 / 价格区间 / 销量 / 主图）。

原理：v.douyin.com 短链 302 跳转到 haohuo.jinritemai.com，跳转地址的 goods_detail
参数里已含商品数据，无需登录、无需渲染页面。
"""
import ipaddress
import json
import random
import socket
import struct
import subprocess
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 '
      '(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1')


DNS_SERVERS = ('223.5.5.5', '119.29.29.29')
ALLOWED_DOMAIN_SUFFIXES = ('douyin.com', 'iesdouyin.com', 'jinritemai.com', 'snssdk.com')


def _is_allowed_url(url):
    try:
        parsed = urlsplit(str(url or '').strip())
    except ValueError:
        return False
    if parsed.scheme not in ('http', 'https'):
        return False
    host = (parsed.hostname or '').lower().rstrip('.')
    if not host or any(ch.isspace() for ch in host):
        return False
    return any(host == d or host.endswith('.' + d) for d in ALLOWED_DOMAIN_SUFFIXES)


def _is_global_ip(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def _dns_query(host, server, timeout=3):
    """最小 DNS A 查询：绕过系统解析器（服务器 systemd-resolved 上游可能失效）。"""
    try:
        tid = random.randint(0, 0xFFFF)
        header = struct.pack('>HHHHHH', tid, 0x0100, 1, 0, 0, 0)
        qname = b''.join(bytes([len(x)]) + x.encode('ascii') for x in host.split('.') if x) + b'\x00'
        packet = header + qname + struct.pack('>HH', 1, 1)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            sock.sendto(packet, (server, 53))
            data, _ = sock.recvfrom(4096)
        finally:
            sock.close()
        if len(data) < 12:
            return ''
        ancount = struct.unpack('>H', data[6:8])[0]
        off = 12
        while off < len(data) and data[off] != 0:
            if data[off] & 0xC0 == 0xC0:
                off += 1
                break
            off += data[off] + 1
        off += 1 + 4  # 结束符 + qtype/qclass
        for _ in range(ancount):
            if off >= len(data):
                break
            if data[off] & 0xC0 == 0xC0:
                off += 2
            else:
                while off < len(data) and data[off] != 0:
                    off += data[off] + 1
                off += 1
            if off + 10 > len(data):
                break
            rtype, rclass, ttl, rdlen = struct.unpack('>HHIH', data[off:off + 10])
            off += 10
            if rtype == 1 and rdlen == 4 and off + 4 <= len(data):
                return '.'.join(str(b) for b in data[off:off + 4])
            off += rdlen
    except Exception:
        return ''
    return ''


def _location_via_dns(url, timeout):
    """先直查公共 DNS 拿 IP，再用 curl --resolve 请求（SNI 与证书仍按域名校验）。"""
    host = urlsplit(url).hostname or ''
    if not host:
        return ''
    ip = ''
    for server in DNS_SERVERS:
        ip = _dns_query(host, server, timeout=min(timeout, 3))
        if ip:
            break
    if not ip or not _is_global_ip(ip):
        return ''
    try:
        out = subprocess.run(
            ['curl', '-s', '-o', '/dev/null', '-w', '%{redirect_url}', '--max-time', str(int(timeout)),
             '--resolve', f'{host}:443:{ip}', '--', url],
            capture_output=True, text=True, timeout=timeout + 3).stdout.strip()
        return out
    except Exception:
        return ''


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # 只要 Location，不跟随后续页面


def _location(url, timeout):
    located = _location_via_dns(url, timeout)
    if located:
        return located
    opener = urllib.request.build_opener(_NoFollow())
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.headers.get('Location') or ''
    except urllib.error.HTTPError as e:
        return e.headers.get('Location') or ''


def parse(url, timeout=6):
    """返回 {title, price_cents, price_max_cents, sales, image} 或空字典。"""
    if not _is_allowed_url(url):
        return {}
    try:
        landing = _location(url, timeout)
    except Exception:
        return {}
    if not landing:
        return {}
    try:
        query = parse_qs(urlsplit(landing).query)
        detail = json.loads(query.get('goods_detail', ['{}'])[0] or '{}')
    except (ValueError, IndexError, TypeError):
        return {}
    if not isinstance(detail, dict) or not detail:
        return {}
    image = ''
    try:
        image = (detail.get('img') or {}).get('url_list', [''])[0]
    except Exception:
        pass
    low = detail.get('min_price')
    high = detail.get('max_price')
    return {
        'title': str(detail.get('title') or '').strip()[:120],
        'price_cents': int(low) if isinstance(low, int) and low > 0 else None,
        'price_max_cents': int(high) if isinstance(high, int) and high > 0 else None,
        'sales': detail.get('sales'),
        'image': image,
        'landing': landing.split('?')[0],
    }
