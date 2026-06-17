from flask import Flask, render_template, request, jsonify, send_from_directory, url_for, Response, redirect, session
from flask_socketio import SocketIO, emit, disconnect
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
from PIL import Image
import json
import os
import io
import base64
import hmac
import secrets
from pathlib import Path
import hashlib
import ipaddress
import socket
import re
import time
from urllib.parse import urljoin, urlparse
import requests

# Copyright Christian Meister 2026

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB max file size
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Strict'
app.config['SESSION_COOKIE_SECURE'] = False  # HTTPS ist bewusst nicht aktiviert.
app.permanent_session_lifetime = timedelta(days=30)

# Client wird als offline betrachtet, wenn er 60 Minuten keinen Heartbeat gesendet hat
OFFLINE_THRESHOLD_MINUTES = 60
HEARTBEAT_RESPONSE_TIMEOUT_SECONDS = 20
HEARTBEAT_REQUEST_INTERVAL_SECONDS = 1800
MAX_ACTIVITY_LOGS = 500
MAX_SCREENSHOT_BYTES = 12 * 1024 * 1024
ALLOWED_UPLOAD_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4', '.mov', '.webm', '.ogg', '.m4v', '.pdf'}
ALLOWED_UPLOAD_MIME_PREFIXES = ('image/', 'video/', 'application/pdf')
LOGIN_WINDOW_SECONDS = 300
MAX_LOGIN_ATTEMPTS = 8
CLIENT_TOKEN_BYTES = 48
DISPLAY_TOKEN_BYTES = 32
MAX_LINK_URL_LENGTH = 2048
MAX_TEXT_FIELD_LENGTH = 160

socketio = SocketIO(app)

# Ensure directories exist
Path(app.config['UPLOAD_FOLDER']).mkdir(parents=True, exist_ok=True)
Path('static/screenshots').mkdir(parents=True, exist_ok=True)
Path('data').mkdir(parents=True, exist_ok=True)

# Data files
CLIENTS_FILE = 'data/clients.json'
GROUPS_FILE = 'data/groups.json'
MEDIA_FILE = 'data/media.json'
LINKS_FILE = 'data/links.json'
ACTIVITY_FILE = 'data/activity.json'
POWER_SCHEDULES_FILE = 'data/power_schedules.json'
POWER_GROUPS_FILE = 'data/power_groups.json'
EMERGENCY_FILE = 'data/emergency.json'
AUTH_FILE = 'data/auth.json'
SESSION_SECRET_FILE = 'data/session_secret.txt'
METADATA_KEY_FILE = 'data/metadata_key.txt'
CLIENT_API_TOKEN_FILE = 'data/client_api_token.txt'
PROXY_TIMEOUT_SECONDS = 15
login_attempts = {}

def load_or_create_session_secret():
    env_secret = os.environ.get('MONITOR_SESSION_SECRET')
    if env_secret:
        return env_secret

    secret_path = Path(SESSION_SECRET_FILE)
    if secret_path.exists():
        existing_secret = secret_path.read_text(encoding='utf-8').strip()
        if existing_secret:
            return existing_secret

    new_secret = secrets.token_urlsafe(48)
    secret_path.write_text(new_secret, encoding='utf-8')
    return new_secret

app.config['SECRET_KEY'] = load_or_create_session_secret()

def load_metadata_key():
    env_key = os.environ.get('MONITOR_METADATA_KEY')
    if env_key:
        return env_key
    key_path = Path(METADATA_KEY_FILE)
    if key_path.exists():
        file_key = key_path.read_text(encoding='utf-8').strip()
        if file_key:
            return file_key
    new_key = secrets.token_urlsafe(32)
    key_path.write_text(new_key, encoding='utf-8')
    return new_key

METADATA_KEY = load_metadata_key()

def load_or_create_client_api_token():
    env_token = os.environ.get('MONITOR_CLIENT_API_TOKEN')
    if env_token:
        return env_token.strip()

    token_path = Path(CLIENT_API_TOKEN_FILE)
    if token_path.exists():
        existing_token = token_path.read_text(encoding='utf-8').strip()
        if existing_token:
            return existing_token

    new_token = secrets.token_urlsafe(48)
    token_path.write_text(new_token, encoding='utf-8')
    return new_token

CLIENT_API_TOKEN = load_or_create_client_api_token()

def hash_token(token):
    return hashlib.sha256(str(token).encode('utf-8')).hexdigest()

def token_matches(candidate, expected):
    return bool(candidate and expected and hmac.compare_digest(str(candidate), str(expected)))

def request_client_token():
    return request.headers.get('X-Client-Token')

def request_display_token():
    return request.headers.get('X-Display-Token') or request.args.get('display_token')

def token_matches_hash(candidate, expected_hash):
    return bool(candidate and expected_hash and hmac.compare_digest(hash_token(candidate), str(expected_hash)))

def ensure_client_secrets(client, force_rotate=False):
    changed = False
    api_token = None
    display_token = None
    if force_rotate or not client.get('api_token_hash'):
        api_token = secrets.token_urlsafe(CLIENT_TOKEN_BYTES)
        client['api_token_hash'] = hash_token(api_token)
        changed = True
    if force_rotate or not client.get('display_token_hash'):
        display_token = secrets.token_urlsafe(DISPLAY_TOKEN_BYTES)
        client['display_token_hash'] = hash_token(display_token)
        changed = True
    return changed, api_token, display_token

def client_has_token(client, token):
    return token_matches_hash(token, client.get('api_token_hash'))

def client_has_display_token(client, token):
    return token_matches_hash(token, client.get('display_token_hash'))

def has_valid_bootstrap_token():
    return token_matches(request_client_token(), CLIENT_API_TOKEN)

def has_valid_client_token(client_id=None, allow_bootstrap=False):
    token = request_client_token()
    if allow_bootstrap and token_matches(token, CLIENT_API_TOKEN):
        return True
    if not client_id:
        return False
    clients = load_json(CLIENTS_FILE, {})
    resolved_client_id = resolve_client_id(client_id, clients)
    client = clients.get(resolved_client_id)
    return bool(client and client_has_token(client, token))

def has_valid_display_token(client_id):
    clients = load_json(CLIENTS_FILE, {})
    resolved_client_id = resolve_client_id(client_id, clients)
    client = clients.get(resolved_client_id)
    return bool(client and client_has_display_token(client, request_display_token()))

def has_valid_socket_token(auth):
    auth = auth or {}
    client_id = auth.get('client_id')
    if token_matches(auth.get('token'), CLIENT_API_TOKEN):
        return True
    if not client_id:
        return False
    clients = load_json(CLIENTS_FILE, {})
    resolved_client_id = resolve_client_id(client_id, clients)
    client = clients.get(resolved_client_id)
    if not client:
        return False
    if auth.get('role') == 'display':
        return client_has_display_token(client, auth.get('token'))
    return client_has_token(client, auth.get('token'))

def get_csrf_token():
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token

def has_valid_csrf_token():
    supplied = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    return token_matches(supplied, session.get('csrf_token'))

def client_auth_required(view):
    def wrapped(*args, **kwargs):
        data = request.get_json(silent=True) or {}
        client_id = kwargs.get('client_id') or data.get('client_id')
        allow_bootstrap = view.__name__ == 'register_client'
        if not has_valid_client_token(client_id, allow_bootstrap=allow_bootstrap):
            return jsonify({'success': False, 'message': 'Client-Token ungueltig oder fehlt'}), 401
        return view(*args, **kwargs)
    wrapped.__name__ = view.__name__
    return wrapped

def admin_or_client_auth_required(view):
    def wrapped(*args, **kwargs):
        client_id = kwargs.get('client_id')
        if is_logged_in() or has_valid_client_token(client_id) or (client_id and has_valid_display_token(client_id)):
            return view(*args, **kwargs)
        return jsonify({'success': False, 'message': 'Authentifizierung erforderlich'}), 401
    wrapped.__name__ = view.__name__
    return wrapped

def prune_login_attempts(now=None):
    now = now or time.time()
    cutoff = now - LOGIN_WINDOW_SECONDS
    for key in list(login_attempts):
        login_attempts[key] = [item for item in login_attempts[key] if item > cutoff]
        if not login_attempts[key]:
            del login_attempts[key]

def login_limited(remote_addr):
    now = time.time()
    prune_login_attempts(now)
    attempts = login_attempts.get(remote_addr, [])
    return len(attempts) >= MAX_LOGIN_ATTEMPTS

def record_failed_login(remote_addr):
    now = time.time()
    prune_login_attempts(now)
    login_attempts.setdefault(remote_addr, []).append(now)

def clear_failed_logins(remote_addr):
    login_attempts.pop(remote_addr, None)

def is_private_or_local_url(parsed_url):
    hostname = parsed_url.hostname
    if not hostname:
        return True
    try:
        addresses = socket.getaddrinfo(hostname, parsed_url.port or (443 if parsed_url.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        return True
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return True
    return False

def safe_proxy_get(target_url, headers):
    current_url = target_url
    for _ in range(5):
        parsed = urlparse(current_url)
        if parsed.scheme not in ('http', 'https') or is_private_or_local_url(parsed):
            raise ValueError('Private or local proxy target blocked')
        response = requests.get(
            current_url,
            timeout=PROXY_TIMEOUT_SECONDS,
            headers=headers,
            allow_redirects=False
        )
        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get('Location')
            if not location:
                return response
            current_url = urljoin(current_url, location)
            continue
        return response
    raise ValueError('Too many redirects')

def safe_child_path(base_dir, filename):
    base_path = Path(base_dir).resolve()
    child_path = (base_path / filename).resolve()
    if base_path not in child_path.parents and child_path != base_path:
        return None
    return child_path

def is_allowed_upload(file):
    extension = Path(file.filename or '').suffix.lower()
    content_type = (file.content_type or '').lower()
    return extension in ALLOWED_UPLOAD_EXTENSIONS and any(
        content_type == allowed.rstrip('/') or content_type.startswith(allowed)
        for allowed in ALLOWED_UPLOAD_MIME_PREFIXES
    )

def upload_content_matches(file):
    extension = Path(file.filename or '').suffix.lower()
    file.stream.seek(0)
    header = file.stream.read(4096)
    file.stream.seek(0)

    if extension == '.pdf':
        return header.startswith(b'%PDF-')

    if extension in {'.jpg', '.jpeg', '.png', '.gif', '.webp'}:
        try:
            image = Image.open(file.stream)
            image.verify()
            file.stream.seek(0)
            expected_formats = {
                '.jpg': 'JPEG',
                '.jpeg': 'JPEG',
                '.png': 'PNG',
                '.gif': 'GIF',
                '.webp': 'WEBP'
            }
            return image.format == expected_formats.get(extension)
        except Exception:
            file.stream.seek(0)
            return False

    if extension in {'.mp4', '.mov', '.m4v'}:
        return len(header) > 12 and b'ftyp' in header[:32]
    if extension == '.webm':
        return header.startswith(b'\x1a\x45\xdf\xa3')
    if extension == '.ogg':
        return header.startswith(b'OggS')

    return False

def clean_text(value, limit=MAX_TEXT_FIELD_LENGTH):
    return str(value or '').strip()[:limit]

def is_safe_user_url(value):
    try:
        parsed = urlparse(str(value or '').strip())
        return parsed.scheme in ('http', 'https') and bool(parsed.netloc) and len(value) <= MAX_LINK_URL_LENGTH
    except Exception:
        return False

def is_safe_display_content(value):
    value = str(value or '').strip()
    if value in ('', 'about:blank'):
        return True
    if value.startswith('/static/uploads/'):
        return True
    return is_safe_user_url(value)

def sanitize_display_config(config):
    if not isinstance(config, dict):
        config = {}
    clean_config = dict(config)
    config_type = config.get('type') if config.get('type') in ('url', 'media') else 'url'
    content = clean_text(config.get('content'), MAX_LINK_URL_LENGTH)
    if not is_safe_display_content(content):
        content = 'about:blank'
    refresh_interval = config.get('refresh_interval', 60)
    try:
        refresh_interval = max(5, min(int(refresh_interval), 86400))
    except Exception:
        refresh_interval = 60
    for playlist_key in ('slides', 'items', 'playlist'):
        if isinstance(config.get(playlist_key), list):
            clean_config[playlist_key] = [
                sanitize_display_config(slide)
                for slide in config[playlist_key]
                if isinstance(slide, dict)
            ][:100]
    clean_config['type'] = config_type
    clean_config['content'] = content
    clean_config['refresh_interval'] = refresh_interval
    clean_config['auto_refresh'] = config.get('auto_refresh') is not False
    return clean_config

def sanitize_filename(filename):
    """Entfernt ungÃ¼ltige Zeichen aus Dateinamen"""
    # Ersetze ungÃ¼ltige Zeichen durch Unterstriche
    return re.sub(r'[<>:"/\\|?*]', '_', filename)

def load_json(filename, default=None):
    if default is None:
        default = {}
    try:
        if os.path.exists(filename):
            with open(filename, 'r', encoding='utf-8-sig') as f:
                return json.load(f)
    except:
        pass
    return default

def save_json(filename, data):
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def xor_crypt_to_text(value, key=METADATA_KEY):
    """Small shared-key encoding for client metadata."""
    if not value:
        return ''
    value_bytes = value.encode('utf-8')
    key_bytes = key.encode('utf-8') or b'monitor-management'
    encrypted = bytes(
        byte ^ key_bytes[index % len(key_bytes)]
        for index, byte in enumerate(value_bytes)
    )
    return base64.urlsafe_b64encode(encrypted).decode('ascii')

def xor_decrypt_from_text(value, key=METADATA_KEY):
    if not value:
        return ''
    try:
        encrypted = base64.urlsafe_b64decode(value.encode('ascii'))
        key_bytes = key.encode('utf-8') or b'monitor-management'
        decrypted = bytes(
            byte ^ key_bytes[index % len(key_bytes)]
            for index, byte in enumerate(encrypted)
        )
        return decrypted.decode('utf-8')
    except Exception:
        return ''

def decrypt_client_metadata(data):
    metadata = data.get('encrypted_metadata')
    if not metadata:
        return {}
    try:
        decoded = xor_decrypt_from_text(metadata)
        return json.loads(decoded) if decoded else {}
    except Exception:
        return {}

def normalize_mac(mac_address):
    clean = re.sub(r'[^0-9A-Fa-f]', '', mac_address or '')
    if len(clean) != 12:
        return ''
    return ':'.join(clean[index:index + 2] for index in range(0, 12, 2)).upper()

def send_magic_packet(mac_address, ip_address=None):
    mac = normalize_mac(mac_address)
    if not mac:
        return False, 'Keine gueltige MAC-Adresse vorhanden'
    mac_bytes = bytes.fromhex(mac.replace(':', ''))
    packet = b'\xff' * 6 + mac_bytes * 16
    targets = ['255.255.255.255']
    if ip_address:
        parts = ip_address.split('.')
        if len(parts) == 4:
            targets.insert(0, '.'.join(parts[:3] + ['255']))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as wol_socket:
            wol_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for target in dict.fromkeys(targets):
                wol_socket.sendto(packet, (target, 9))
                wol_socket.sendto(packet, (target, 7))
        return True, f'Magic Packet an {mac} gesendet'
    except Exception as error:
        return False, str(error)

def make_proxy_url(url):
    from urllib.parse import quote
    return '/proxy?url=' + quote(url, safe='')

def rewrite_proxy_html(html, base_url):
    def rewrite_attr(match):
        attr = match.group(1)
        quote = match.group(2)
        value = match.group(3).strip()
        if (
            not value
            or value.startswith('#')
            or value.startswith('data:')
            or value.startswith('blob:')
            or value.startswith('mailto:')
            or value.startswith('tel:')
            or value.startswith('javascript:')
            or value.startswith('/proxy?url=')
        ):
            return match.group(0)
        absolute = urljoin(base_url, value)
        return f'{attr}={quote}{make_proxy_url(absolute)}{quote}'

    html = re.sub(r'\b(src|href|action)=(["\'])(.*?)\2', rewrite_attr, html, flags=re.IGNORECASE)
    html = re.sub(
        r'url\((["\']?)(?!data:|blob:|/proxy\?url=)([^)"\']+)\1\)',
        lambda match: f'url("{make_proxy_url(urljoin(base_url, match.group(2).strip()))}")',
        html,
        flags=re.IGNORECASE
    )
    return html

def proxy_bootstrap_script(base_url):
    escaped_base_url = json.dumps(base_url)
    return f"""
<script>
(function() {{
  const proxyBaseUrl = {escaped_base_url};
  function toProxyUrl(value) {{
    try {{
      const raw = String(value || '');
      if (!raw || raw.startsWith('#') || raw.startsWith('data:') || raw.startsWith('blob:')) return value;
      if (raw.startsWith('/proxy?url=')) return raw;
      const absolute = new URL(raw, proxyBaseUrl).href;
      return '/proxy?url=' + encodeURIComponent(absolute);
    }} catch (error) {{
      return value;
    }}
  }}

  const originalFetch = window.fetch;
  if (originalFetch) {{
    window.fetch = function(input, init) {{
      if (input instanceof Request) {{
        input = new Request(toProxyUrl(input.url), input);
      }} else {{
        input = toProxyUrl(input);
      }}
      return originalFetch.call(this, input, init);
    }};
  }}

  const originalOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, url) {{
    arguments[1] = toProxyUrl(url);
    return originalOpen.apply(this, arguments);
  }};
}})();
</script>
"""

def get_effective_client_config(client_id, clients=None, groups=None):
    emergency = load_json(EMERGENCY_FILE, {})
    if emergency.get('active') and emergency.get('display_config'):
        return emergency['display_config']

    clients = clients or load_json(CLIENTS_FILE, {})
    groups = groups or load_json(GROUPS_FILE, {})
    client = clients.get(client_id)
    if not client:
        return {
            'type': 'url',
            'content': 'about:blank',
            'refresh_interval': 60,
            'auto_refresh': True
        }
    if client.get('group_id'):
        group = groups.get(client['group_id'])
        if group and group.get('display_config'):
            return group['display_config']
    return client.get('display_config', {
        'type': 'url',
        'content': 'about:blank',
        'refresh_interval': 60,
        'auto_refresh': True
    })

def find_duplicate_client_id(clients, incoming_client_id, hostname='', ip_address='', mac_address=''):
    hostname = (hostname or '').strip().lower()
    ip_address = (ip_address or '').strip()
    mac_address = normalize_mac(mac_address)

    if mac_address:
        for existing_id, client in clients.items():
            if existing_id != incoming_client_id and normalize_mac(client.get('mac_address')) == mac_address:
                return existing_id

    for existing_id, client in clients.items():
        if existing_id == incoming_client_id:
            continue
        same_hostname = hostname and (client.get('hostname') or '').strip().lower() == hostname
        same_ip = ip_address and ip_address in (client.get('ip'), client.get('remote_addr'))
        existing_has_mac = bool(normalize_mac(client.get('mac_address')))
        incoming_has_no_mac = not mac_address
        if same_hostname and same_ip and (existing_has_mac or incoming_has_no_mac):
            return existing_id

    return None

def merge_client_records(primary, duplicate):
    merged = dict(primary)
    for field in ('custom_name', 'subtitle', 'anydesk_id', 'group_id'):
        if not merged.get(field) and duplicate.get(field):
            merged[field] = duplicate[field]
    if not merged.get('display_config') or merged.get('display_config', {}).get('content') == 'about:blank':
        if duplicate.get('display_config') and duplicate.get('display_config', {}).get('content') != 'about:blank':
            merged['display_config'] = duplicate['display_config']
    for field in ('first_seen', 'last_seen', 'last_screenshot', 'ip', 'remote_addr', 'mac_address', 'platform', 'screenshot_file'):
        if not merged.get(field) and duplicate.get(field):
            merged[field] = duplicate[field]
    return merged

def resolve_client_id(client_id, clients):
    if client_id in clients:
        return client_id
    hostname = client_id.rsplit('_', 1)[0] if '_' in client_id else client_id
    candidates = [
        (existing_id, client)
        for existing_id, client in clients.items()
        if client.get('hostname') == hostname
    ]
    if len(candidates) == 1:
        return candidates[0][0]
    candidates_with_mac = [
        item for item in candidates
        if normalize_mac(item[1].get('mac_address'))
    ]
    if len(candidates_with_mac) == 1:
        return candidates_with_mac[0][0]
    return client_id

def is_client_online(last_seen_str):
    """PrÃ¼ft ob ein Client online ist (innerhalb der letzten 60 Minuten)"""
    if not last_seen_str:
        return False
    try:
        last_seen = datetime.fromisoformat(last_seen_str)
        threshold = datetime.now() - timedelta(minutes=OFFLINE_THRESHOLD_MINUTES)
        return last_seen > threshold
    except:
        return False

def get_client_connection_status(client):
    if client.get('reachability_status') == 'unreachable':
        return 'unreachable'
    if not is_client_online(client.get('last_seen')):
        return 'offline'
    return 'online'

def get_client_status_label(status):
    return {
        'online': 'Online',
        'unreachable': 'Nicht erreichbar',
        'offline': 'Offline'
    }.get(status, 'Offline')

def heartbeat_request_expired_without_response(client):
    requested_at = client.get('last_heartbeat_request')
    if not requested_at:
        return False
    try:
        request_time = datetime.fromisoformat(requested_at)
        response_time = datetime.fromisoformat(client.get('last_heartbeat_response')) if client.get('last_heartbeat_response') else None
    except Exception:
        return False
    if response_time and response_time > request_time:
        return False
    return datetime.now() - request_time >= timedelta(seconds=HEARTBEAT_RESPONSE_TIMEOUT_SECONDS)

def normalize_client_reachability(clients):
    changed = False
    for client_id, client in clients.items():
        if not is_client_online(client.get('last_seen')):
            if client.get('reachability_status') != 'offline':
                client['reachability_status'] = 'offline'
                changed = True
            continue
        if heartbeat_request_expired_without_response(client):
            if client.get('reachability_status') != 'unreachable':
                client['reachability_status'] = 'unreachable'
                changed = True
    if changed:
        save_json(CLIENTS_FILE, clients)
    return clients

def log_activity(event_type, details, client_id=None):
    activities = load_json(ACTIVITY_FILE, [])
    activity = {
        'timestamp': datetime.now().isoformat(),
        'type': event_type,
        'details': details,
        'client_id': client_id
    }
    activities.append(activity)
    
    # Delete logs older than 1 week
    one_week_ago = datetime.now() - timedelta(days=7)
    activities = [a for a in activities if datetime.fromisoformat(a['timestamp']) > one_week_ago]
    
    # Keep only last 500 activities (after filtering old ones)
    activities = activities[-MAX_ACTIVITY_LOGS:]
    save_json(ACTIVITY_FILE, activities)

def mark_client_checking(client_id, clients=None):
    clients = clients or load_json(CLIENTS_FILE, {})
    client_id = resolve_client_id(client_id, clients)
    if client_id not in clients:
        return None, clients

    requested_at = datetime.now().isoformat()
    clients[client_id]['last_heartbeat_request'] = requested_at
    save_json(CLIENTS_FILE, clients)
    socketio.start_background_task(check_heartbeat_response, client_id, requested_at)
    return requested_at, clients

def check_heartbeat_response(client_id, requested_at):
    socketio.sleep(HEARTBEAT_RESPONSE_TIMEOUT_SECONDS)
    clients = load_json(CLIENTS_FILE, {})
    client = clients.get(client_id)
    if not client:
        return

    if client.get('last_heartbeat_request') != requested_at:
        return

    try:
        request_time = datetime.fromisoformat(requested_at)
        last_heartbeat_response = datetime.fromisoformat(client.get('last_heartbeat_response')) if client.get('last_heartbeat_response') else None
    except Exception:
        last_heartbeat_response = None

    if last_heartbeat_response and last_heartbeat_response > request_time:
        return

    if is_client_online(client.get('last_seen')):
        client['reachability_status'] = 'unreachable'
        clients[client_id] = client
        save_json(CLIENTS_FILE, clients)
        socketio.emit('client_status_updated', {
            'client_id': client_id,
            'status': 'unreachable',
            'last_seen': client.get('last_seen')
        })
        log_activity('heartbeat_unreachable', f'No heartbeat response within {HEARTBEAT_RESPONSE_TIMEOUT_SECONDS} seconds for client: {client_id}', client_id)

def verify_password_hash(stored_hash, password):
    try:
        method, salt, expected_hash = stored_hash.split('$', 2)
        algorithm, digest_name, iterations = method.split(':', 2)
        if algorithm != 'pbkdf2':
            return False
        calculated = hashlib.pbkdf2_hmac(
            digest_name,
            password.encode('utf-8'),
            base64.b64decode(salt),
            int(iterations)
        )
        return hmac.compare_digest(base64.b64encode(calculated).decode('ascii'), expected_hash)
    except Exception:
        return False

def get_auth_config():
    return load_json(AUTH_FILE, {})

def is_logged_in():
    return session.get('authenticated') is True

@app.context_processor
def inject_security_context():
    return {'csrf_token': get_csrf_token() if is_logged_in() else ''}

def is_public_request():
    if request.endpoint == 'static':
        if request.path.startswith('/static/screenshots/'):
            return is_logged_in()
        return True
    if request.endpoint in ('login', 'display_auto_page', 'display_page', 'get_client_config', 'register_client', 'upload_screenshot'):
        return True
    if request.path.startswith('/socket.io/'):
        return True
    return False

@app.before_request
def require_login():
    if is_public_request() or is_logged_in():
        return None
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'message': 'Login erforderlich'}), 401
    return redirect(url_for('login', next=request.full_path if request.query_string else request.path))

@app.before_request
def require_csrf_for_admin_mutations():
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None
    if request.endpoint in ('login', 'register_client', 'upload_screenshot'):
        return None
    if not is_logged_in():
        return None
    if not has_valid_csrf_token():
        return jsonify({'success': False, 'message': 'CSRF-Token fehlt oder ist ungueltig'}), 403

@app.after_request
def add_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    response.headers.setdefault('Cache-Control', 'no-store')
    return response

# Routes
@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ''
    if request.method == 'POST':
        remote_addr = request.remote_addr or 'unknown'
        if login_limited(remote_addr):
            return render_template('login.html', error='Zu viele Login-Versuche. Bitte spaeter erneut versuchen.'), 429
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        remember = request.form.get('remember') == 'on'
        auth_config = get_auth_config()

        if username == auth_config.get('username') and verify_password_hash(auth_config.get('password_hash', ''), password):
            session.clear()
            session['authenticated'] = True
            session['username'] = username
            session['csrf_token'] = secrets.token_urlsafe(32)
            session.permanent = remember
            clear_failed_logins(remote_addr)
            target = request.args.get('next') or url_for('index')
            if not target.startswith('/'):
                target = url_for('index')
            return redirect(target)
        record_failed_login(remote_addr)
        error = 'Benutzername oder Passwort ist falsch.'

    return render_template('login.html', error=error)

@app.route('/logout', methods=['GET', 'POST'])
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/clients', methods=['GET'])
def get_clients():
    clients = load_json(CLIENTS_FILE, {})
    clients = normalize_client_reachability(clients)
    public_clients = {}
    
    # FÃ¼ge Online-Status zu jedem Client hinzu
    for client_id, client in clients.items():
        public_client = dict(client)
        status = get_client_connection_status(client)
        public_client['connection_status'] = status
        public_client['status_label'] = get_client_status_label(status)
        public_client['is_online'] = status == 'online'
        public_client.pop('api_token_hash', None)
        public_client.pop('display_token_hash', None)
        public_clients[client_id] = public_client
    
    return jsonify(public_clients)

@app.route('/api/client/register', methods=['POST'])
@client_auth_required
def register_client():
    data = request.get_json(silent=True) or {}
    client_id = clean_text(data.get('client_id'), 120)
    if not client_id:
        return jsonify({'success': False, 'message': 'Client-ID fehlt'}), 400
    bootstrap_registration = has_valid_bootstrap_token()
    metadata = decrypt_client_metadata(data)
    hostname = data.get('hostname', 'Unknown')
    ip_address = metadata.get('ip_address') or data.get('ip_address') or request.remote_addr
    mac_address = normalize_mac(metadata.get('mac_address') or data.get('mac_address'))
    
    clients = load_json(CLIENTS_FILE, {})
    duplicate_id = find_duplicate_client_id(clients, client_id, hostname, ip_address, mac_address)
    if duplicate_id:
        duplicate_record = clients.pop(client_id, {}) if client_id in clients else {}
        clients[duplicate_id] = merge_client_records(clients[duplicate_id], duplicate_record)
        client_id = duplicate_id
    
    # Track online/offline status changes
    was_online = False
    if client_id in clients:
        was_online = is_client_online(clients[client_id].get('last_seen'))
    
    if client_id not in clients:
        clients[client_id] = {
            'id': client_id,
            'hostname': hostname,
            'custom_name': '',
            'subtitle': '',
            'first_seen': datetime.now().isoformat(),
            'anydesk_id': '',
            'display_config': {
                'type': 'url',
                'content': 'about:blank',
                'refresh_interval': 60,
                'auto_refresh': True
            },
            'group_id': None,
            'was_online': True
        }
        log_activity('client_registered', f'New client registered: {client_id}', client_id)
        log_activity('client_online', f'Client came online: {client_id}', client_id)
    else:
        # Log online status change
        if not was_online:
            log_activity('client_online', f'Client came online: {client_id}', client_id)
            clients[client_id]['was_online'] = True
    
    clients[client_id]['last_seen'] = datetime.now().isoformat()
    clients[client_id]['reachability_status'] = 'online'
    clients[client_id]['last_heartbeat_response'] = clients[client_id]['last_seen']
    clients[client_id]['hostname'] = hostname or clients[client_id].get('hostname', 'Unknown')
    if data.get('anydesk_id'):
        clients[client_id]['anydesk_id'] = clean_text(data.get('anydesk_id'), 80)
    clients[client_id]['ip'] = ip_address
    clients[client_id]['remote_addr'] = request.remote_addr
    if mac_address:
        clients[client_id]['mac_address'] = mac_address
    clients[client_id]['metadata_encrypted'] = bool(data.get('encrypted_metadata'))
    platform_info = metadata.get('platform') or data.get('platform')
    if platform_info:
        clients[client_id]['platform'] = clean_text(platform_info, 160)

    secrets_changed, api_token, display_token = ensure_client_secrets(clients[client_id], force_rotate=bootstrap_registration)
    if secrets_changed:
        log_activity('client_secrets_rotated', f'Client secrets created for: {client_id}', client_id)
    
    save_json(CLIENTS_FILE, clients)
    socketio.emit('heartbeat_updated', {
        'client_id': client_id,
        'timestamp': clients[client_id]['last_seen'],
        'status': 'online'
    })
    
    # Return display config
    config = get_effective_client_config(client_id, clients)
    
    return jsonify({
        'success': True,
        'config': config,
        'client_token': api_token,
        'display_token': display_token
    })

@app.route('/api/client/<client_id>/screenshot', methods=['POST'])
@client_auth_required
def upload_screenshot(client_id):
    clients = load_json(CLIENTS_FILE, {})
    client_id = resolve_client_id(client_id, clients)
    data = request.json or {}
    screenshot_data = data.get('screenshot')
    
    if screenshot_data:
        # Remove data:image/png;base64, prefix if present
        if ',' in screenshot_data:
            screenshot_data = screenshot_data.split(',')[1]
        
        # Sanitize client_id for filename
        safe_client_id = sanitize_filename(client_id)
        screenshot_path = safe_child_path('static/screenshots', f'{safe_client_id}.png')
        if not screenshot_path:
            return jsonify({'success': False, 'error': 'Invalid screenshot path'}), 400
        
        try:
            image_bytes = base64.b64decode(screenshot_data, validate=True)
            if len(image_bytes) > MAX_SCREENSHOT_BYTES:
                return jsonify({'success': False, 'error': 'Screenshot too large'}), 413
            image = Image.open(io.BytesIO(image_bytes))
            if image.format != 'PNG':
                return jsonify({'success': False, 'error': 'Only PNG screenshots are accepted'}), 400
            image.verify()
            with open(screenshot_path, 'wb') as f:
                f.write(image_bytes)
            
            if client_id in clients:
                clients[client_id]['last_screenshot'] = datetime.now().isoformat()
                clients[client_id]['last_seen'] = clients[client_id]['last_screenshot']
                clients[client_id]['reachability_status'] = 'online'
                clients[client_id]['last_heartbeat_response'] = clients[client_id]['last_screenshot']
                clients[client_id]['screenshot_file'] = safe_client_id
                save_json(CLIENTS_FILE, clients)
                
                # Benachrichtige alle verbundenen Browser Ã¼ber neuen Screenshot
                socketio.emit('screenshot_updated', {
                    'client_id': client_id,
                    'screenshot_url': f'/static/screenshots/{safe_client_id}.png',
                    'timestamp': datetime.now().isoformat()
                })
                socketio.emit('heartbeat_updated', {
                    'client_id': client_id,
                    'timestamp': clients[client_id]['last_seen'],
                    'status': 'online'
                })
            
            return jsonify({'success': True})
        except Exception as e:
            print(f"Error saving screenshot: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    return jsonify({'success': False, 'error': 'No screenshot data'}), 400

@app.route('/api/client/<client_id>/request-screenshot', methods=['POST'])
def request_screenshot(client_id):
    """Request a new screenshot from client via WebSocket"""
    # Sende die Anfrage an den spezifischen Client
    socketio.emit('screenshot_request', {'client_id': client_id})
    return jsonify({'success': True, 'message': 'Screenshot requested'})

@app.route('/api/client/<client_id>/request-heartbeat', methods=['POST'])
def request_heartbeat(client_id):
    """Request an immediate heartbeat from one client via WebSocket."""
    clients = load_json(CLIENTS_FILE, {})
    requested_at, clients = mark_client_checking(client_id, clients)
    if not requested_at:
        return jsonify({'success': False, 'message': 'Client not found'}), 404
    client_id = resolve_client_id(client_id, clients)
    socketio.emit('heartbeat_request', {'client_id': client_id})
    return jsonify({'success': True, 'message': 'Heartbeat requested'})

@app.route('/api/client/<client_id>/open-fullscreen', methods=['POST'])
def open_client_fullscreen(client_id):
    """Open the client's display page in Chrome fullscreen mode."""
    clients = load_json(CLIENTS_FILE, {})
    client_id = resolve_client_id(client_id, clients)
    if client_id not in clients:
        return jsonify({'success': False, 'message': 'Client not found'}), 404

    socketio.emit('display_command', {
        'client_id': client_id,
        'action': 'open_fullscreen'
    })
    log_activity('display_fullscreen_requested', f'Chrome fullscreen requested for client: {client_id}', client_id)
    return jsonify({'success': True, 'message': 'Vollbild-Anzeige wird am Client geöffnet'})

@app.route('/api/clients/request-screenshots', methods=['POST'])
def request_all_screenshots():
    clients = load_json(CLIENTS_FILE, {})
    for client_id in clients:
        socketio.emit('screenshot_request', {'client_id': client_id})
    return jsonify({'success': True, 'count': len(clients)})

@app.route('/api/clients/request-heartbeats', methods=['POST'])
def request_all_heartbeats():
    clients = load_json(CLIENTS_FILE, {})
    for client_id in list(clients):
        mark_client_checking(client_id, clients)
        socketio.emit('heartbeat_request', {'client_id': client_id})
    return jsonify({'success': True, 'count': len(clients)})

@app.route('/api/client/<client_id>/power', methods=['POST'])
def client_power_action(client_id):
    data = request.json or {}
    action = data.get('action')
    clients = load_json(CLIENTS_FILE, {})
    client = clients.get(client_id)
    if not client:
        return jsonify({'success': False, 'message': 'Client not found'}), 404

    if action == 'hibernate':
        socketio.emit('power_command', {'client_id': client_id, 'action': 'hibernate'})
        log_activity('power_hibernate_requested', f'Hibernate requested for client: {client_id}', client_id)
        return jsonify({'success': True, 'message': 'Hibernate command sent'})

    if action == 'restart':
        socketio.emit('power_command', {'client_id': client_id, 'action': 'restart'})
        log_activity('power_restart_requested', f'Restart requested for client: {client_id}', client_id)
        return jsonify({'success': True, 'message': 'Restart command sent'})

    if action == 'wake':
        socketio.emit('power_command', {'client_id': client_id, 'action': 'wake_notice'})
        success, message = send_magic_packet(client.get('mac_address'), client.get('ip'))
        if success:
            log_activity('power_wake_requested', f'Wake-on-LAN sent for client: {client_id}', client_id)
        return jsonify({'success': success, 'message': message}), 200 if success else 400

    return jsonify({'success': False, 'message': 'Unsupported power action'}), 400

@app.route('/api/groups/<group_id>/power', methods=['POST'])
def group_power_action(group_id):
    data = request.json or {}
    action = data.get('action')
    groups = load_json(GROUPS_FILE, {})
    clients = load_json(CLIENTS_FILE, {})
    group = groups.get(group_id)
    if not group:
        return jsonify({'success': False, 'message': 'Group not found'}), 404

    results = {}
    for client_id in group.get('client_ids', []):
        client = clients.get(client_id)
        if not client:
            results[client_id] = {'success': False, 'message': 'Client not found'}
            continue
        if action == 'hibernate':
            socketio.emit('power_command', {'client_id': client_id, 'action': 'hibernate'})
            results[client_id] = {'success': True, 'message': 'Hibernate command sent'}
        elif action == 'restart':
            socketio.emit('power_command', {'client_id': client_id, 'action': 'restart'})
            results[client_id] = {'success': True, 'message': 'Restart command sent'}
        elif action == 'wake':
            socketio.emit('power_command', {'client_id': client_id, 'action': 'wake_notice'})
            success, message = send_magic_packet(client.get('mac_address'), client.get('ip'))
            results[client_id] = {'success': success, 'message': message}
        else:
            return jsonify({'success': False, 'message': 'Unsupported power action'}), 400

    log_activity(f'group_power_{action}', f'Power action {action} requested for group: {group_id}')
    return jsonify({'success': True, 'results': results})

@app.route('/api/client/<client_id>/power-schedule', methods=['GET', 'POST', 'DELETE'])
def client_power_schedule(client_id):
    schedules = load_json(POWER_SCHEDULES_FILE, {})

    if request.method == 'GET':
        return jsonify(schedules.get(client_id, {
            'enabled': False,
            'hibernate_time': '',
            'restart_time': '',
            'wake_time': ''
        }))

    if request.method == 'DELETE':
        schedules.pop(client_id, None)
        save_json(POWER_SCHEDULES_FILE, schedules)
        log_activity('power_schedule_deleted', f'Power schedule deleted for client: {client_id}', client_id)
        return jsonify({'success': True})

    data = request.json or {}
    hibernate_time = data.get('hibernate_time', '')
    restart_time = data.get('restart_time', '')
    wake_time = data.get('wake_time', '')
    time_pattern = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
    if hibernate_time and not time_pattern.match(hibernate_time):
        return jsonify({'success': False, 'message': 'Invalid hibernate time'}), 400
    if restart_time and not time_pattern.match(restart_time):
        return jsonify({'success': False, 'message': 'Invalid restart time'}), 400
    if wake_time and not time_pattern.match(wake_time):
        return jsonify({'success': False, 'message': 'Invalid wake time'}), 400

    schedules[client_id] = {
        'client_id': client_id,
        'enabled': bool(data.get('enabled', True)),
        'hibernate_time': hibernate_time,
        'restart_time': restart_time,
        'wake_time': wake_time,
        'last_hibernate_run': schedules.get(client_id, {}).get('last_hibernate_run'),
        'last_restart_run': schedules.get(client_id, {}).get('last_restart_run'),
        'last_wake_run': schedules.get(client_id, {}).get('last_wake_run')
    }
    save_json(POWER_SCHEDULES_FILE, schedules)
    log_activity('power_schedule_saved', f'Power schedule saved for client: {client_id}', client_id)
    return jsonify({'success': True, 'schedule': schedules[client_id]})

@app.route('/api/power-schedules', methods=['GET'])
def get_power_schedules():
    return jsonify(load_json(POWER_SCHEDULES_FILE, {}))

@app.route('/api/power-groups', methods=['GET', 'POST'])
def power_groups():
    try:
        power_groups_data = load_json(POWER_GROUPS_FILE, {})
        power_groups_changed = normalize_power_groups(power_groups_data)

        if request.method == 'GET':
            if power_groups_changed:
                save_json(POWER_GROUPS_FILE, power_groups_data)
            return jsonify(power_groups_data)

        data = request.json or {}
        group_id = f"power_group_{int(time.time() * 1000)}"
        schedule = data.get('schedule') if isinstance(data.get('schedule'), dict) else {}
        validation_error = validate_power_schedule(schedule)
        if validation_error:
            return jsonify({'success': False, 'message': validation_error}), 400

        power_groups_data[group_id] = {
            'id': group_id,
            'name': data.get('name', 'Power-Gruppe'),
            'client_ids': data.get('client_ids', []),
            'schedule': normalize_power_schedule(schedule)
        }
        save_json(POWER_GROUPS_FILE, power_groups_data)
        log_activity('power_group_created', f'Power group created: {power_groups_data[group_id]["name"]}')
        return jsonify({'success': True, 'group': power_groups_data[group_id]})
    except Exception as error:
        return jsonify({'success': False, 'message': f'Power group error: {error}'}), 500

@app.route('/api/power-groups/<group_id>', methods=['PUT', 'DELETE'])
def power_group_detail(group_id):
    power_groups_data = load_json(POWER_GROUPS_FILE, {})
    normalize_power_groups(power_groups_data)
    if group_id not in power_groups_data:
        return jsonify({'success': False, 'message': 'Power group not found'}), 404

    if request.method == 'DELETE':
        deleted_name = power_groups_data[group_id].get('name', group_id)
        del power_groups_data[group_id]
        save_json(POWER_GROUPS_FILE, power_groups_data)
        log_activity('power_group_deleted', f'Power group deleted: {deleted_name}')
        return jsonify({'success': True})

    data = request.json or {}
    existing_schedule = power_groups_data[group_id].get('schedule', {})
    posted_schedule = data.get('schedule') if isinstance(data.get('schedule'), dict) else {}
    schedule = {**existing_schedule, **posted_schedule}
    validation_error = validate_power_schedule(schedule)
    if validation_error:
        return jsonify({'success': False, 'message': validation_error}), 400

    power_groups_data[group_id]['name'] = data.get('name', power_groups_data[group_id].get('name', 'Power-Gruppe'))
    power_groups_data[group_id]['client_ids'] = data.get('client_ids', [])
    power_groups_data[group_id]['schedule'] = normalize_power_schedule(schedule)
    save_json(POWER_GROUPS_FILE, power_groups_data)
    log_activity('power_group_updated', f'Power group updated: {power_groups_data[group_id]["name"]}')
    return jsonify({'success': True, 'group': power_groups_data[group_id]})

def validate_power_schedule(schedule):
    if not isinstance(schedule, dict):
        return 'Invalid schedule'
    time_pattern = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
    for field in ('hibernate_time', 'restart_time', 'wake_time'):
        value = schedule.get(field, '')
        if value and not time_pattern.match(value):
            return f'Invalid {field}'
    days = schedule.get('days', [])
    if days and (
        not isinstance(days, list)
        or any(str(day) not in ('0', '1', '2', '3', '4', '5', '6') for day in days)
    ):
        return 'Invalid days'
    return None

def normalize_power_schedule(schedule):
    if not isinstance(schedule, dict):
        schedule = {}
    source_days = schedule.get('days', [])
    days = [int(day) for day in source_days if str(day) in ('0', '1', '2', '3', '4', '5', '6')]
    return {
        'enabled': bool(schedule.get('enabled', True)),
        'hibernate_time': schedule.get('hibernate_time', ''),
        'restart_time': schedule.get('restart_time', ''),
        'wake_time': schedule.get('wake_time', ''),
        'days': days,
        'last_hibernate_run': schedule.get('last_hibernate_run'),
        'last_restart_run': schedule.get('last_restart_run'),
        'last_wake_run': schedule.get('last_wake_run')
    }

def normalize_power_groups(power_groups_data):
    changed = False
    for group in power_groups_data.values():
        schedule = group.setdefault('schedule', {})
        normalized_schedule = normalize_power_schedule(schedule)
        if schedule != normalized_schedule:
            group['schedule'] = normalized_schedule
            changed = True
    return changed

@app.route('/api/emergency', methods=['GET', 'POST'])
def emergency_settings():
    if request.method == 'GET':
        return jsonify(load_json(EMERGENCY_FILE, {
            'active': False,
            'media_url': '',
            'display_config': None
        }))

    data = request.json or {}
    media_url = clean_text(data.get('media_url', ''), MAX_LINK_URL_LENGTH)
    if media_url and not is_safe_display_content(media_url):
        return jsonify({'success': False, 'message': 'Ungueltige Medien-URL'}), 400
    emergency = load_json(EMERGENCY_FILE, {})
    emergency['media_url'] = media_url
    emergency['display_config'] = {
        'type': 'media',
        'content': media_url,
        'refresh_interval': 60,
        'auto_refresh': False,
        'render_mode': 'wrapper',
        'emergency': True
    } if media_url else None
    save_json(EMERGENCY_FILE, emergency)
    log_activity('emergency_config_saved', 'Emergency media configured')
    return jsonify({'success': True, 'emergency': emergency})

@app.route('/api/emergency/activate', methods=['POST'])
def activate_emergency():
    emergency = load_json(EMERGENCY_FILE, {})
    if not emergency.get('display_config'):
        return jsonify({'success': False, 'message': 'Kein Feueralarm-Medium konfiguriert'}), 400

    emergency['active'] = True
    emergency['activated_at'] = datetime.now().isoformat()
    save_json(EMERGENCY_FILE, emergency)
    clients = load_json(CLIENTS_FILE, {})
    for client_id in clients:
        socketio.emit('config_update', {
            'client_id': client_id,
            'config': emergency['display_config']
        })
    log_activity('emergency_activated', 'Emergency display activated for all clients')
    return jsonify({'success': True, 'emergency': emergency})

@app.route('/api/emergency/deactivate', methods=['POST'])
def deactivate_emergency():
    emergency = load_json(EMERGENCY_FILE, {})
    emergency['active'] = False
    emergency['deactivated_at'] = datetime.now().isoformat()
    save_json(EMERGENCY_FILE, emergency)

    clients = load_json(CLIENTS_FILE, {})
    for client_id in clients:
        socketio.emit('config_update', {
            'client_id': client_id,
            'config': get_effective_client_config(client_id, clients)
        })
    log_activity('emergency_deactivated', 'Emergency display deactivated')
    return jsonify({'success': True, 'emergency': emergency})

@app.route('/api/client/<client_id>/config', methods=['GET'])
@admin_or_client_auth_required
def get_client_config(client_id):
    clients = load_json(CLIENTS_FILE, {})
    client_id = resolve_client_id(client_id, clients)
    
    if client_id in clients:
        return jsonify({
            'success': True,
            'config': get_effective_client_config(client_id, clients)
        })
    
    return jsonify({
        'success': False,
        'config': {
            'type': 'url',
            'content': 'about:blank',
            'refresh_interval': 60,
            'auto_refresh': True
        }
    })

@app.route('/api/client/<client_id>/update', methods=['POST'])
def update_client(client_id):
    data = request.get_json(silent=True) or {}
    clients = load_json(CLIENTS_FILE, {})
    client_id = resolve_client_id(client_id, clients)
    
    if client_id in clients:
        if 'anydesk_id' in data:
            clients[client_id]['anydesk_id'] = clean_text(data['anydesk_id'], 80)
        
        if 'custom_name' in data:
            clients[client_id]['custom_name'] = clean_text(data['custom_name'])
        
        if 'subtitle' in data:
            clients[client_id]['subtitle'] = clean_text(data['subtitle'])
        
        if 'display_config' in data:
            clients[client_id]['display_config'] = sanitize_display_config(data['display_config'])
            log_activity('config_changed', f'Display config updated for {client_id}', client_id)
            
            effective_config = get_effective_client_config(client_id, clients)
            socketio.emit('config_update', {
                'client_id': client_id,
                'config': effective_config
            })
            socketio.emit('screenshot_request', {'client_id': client_id})
        
        if 'group_id' in data:
            old_group = clients[client_id].get('group_id')
            clients[client_id]['group_id'] = data['group_id']
            log_activity('group_changed', f'Client {client_id} moved from group {old_group} to {data["group_id"]}', client_id)
        
        save_json(CLIENTS_FILE, clients)
        return jsonify({'success': True})
    
    return jsonify({'success': False, 'message': 'Client not found'})

@app.route('/api/client/<client_id>/delete', methods=['DELETE'])
def delete_client(client_id):
    clients = load_json(CLIENTS_FILE, {})
    
    if client_id in clients:
        screenshot_file = clients[client_id].get('screenshot_file', sanitize_filename(client_id))
        del clients[client_id]
        save_json(CLIENTS_FILE, clients)
        
        # Delete screenshot
        screenshot_path = safe_child_path('static/screenshots', f'{screenshot_file}.png')
        if screenshot_path and screenshot_path.exists():
            os.remove(screenshot_path)
        
        log_activity('client_deleted', f'Client deleted: {client_id}', client_id)
        return jsonify({'success': True})
    
    return jsonify({'success': False, 'message': 'Client not found'})

# Groups
@app.route('/api/groups', methods=['GET'])
def get_groups():
    groups = load_json(GROUPS_FILE, {})
    return jsonify(groups)

@app.route('/api/groups', methods=['POST'])
def create_group():
    data = request.json
    groups = load_json(GROUPS_FILE, {})
    
    group_id = f"group_{len(groups) + 1}"
    client_ids = data.get('client_ids', [])
    
    groups[group_id] = {
        'id': group_id,
        'name': data.get('name', 'New Group'),
        'created': datetime.now().isoformat(),
        'display_config': sanitize_display_config(data.get('display_config', {
            'type': 'url',
            'content': 'about:blank',
            'refresh_interval': 60,
            'auto_refresh': True
        })),
        'client_ids': client_ids
    }
    
    # Update client group assignments
    clients = load_json(CLIENTS_FILE, {})
    for client_id in client_ids:
        if client_id in clients:
            clients[client_id]['group_id'] = group_id
    save_json(CLIENTS_FILE, clients)
    
    save_json(GROUPS_FILE, groups)
    log_activity('group_created', f'Group created: {groups[group_id]["name"]}')
    
    # Emit config update to all affected clients
    for client_id in client_ids:
        socketio.emit('config_update', {
            'client_id': client_id,
            'config': groups[group_id]['display_config']
        })
    
    return jsonify({'success': True, 'group': groups[group_id]})

@app.route('/api/groups/<group_id>', methods=['PUT'])
def update_group(group_id):
    data = request.json
    groups = load_json(GROUPS_FILE, {})
    
    if group_id in groups:
        if 'name' in data:
            groups[group_id]['name'] = data['name']
        if 'display_config' in data:
            groups[group_id]['display_config'] = sanitize_display_config(data['display_config'])
            log_activity('group_config_changed', f'Display config updated for group {group_id}')
        if 'client_ids' in data:
            groups[group_id]['client_ids'] = data['client_ids']
            
            # Update client group assignments
            clients = load_json(CLIENTS_FILE, {})
            for client_id in clients:
                if client_id in data['client_ids']:
                    clients[client_id]['group_id'] = group_id
                elif clients[client_id].get('group_id') == group_id:
                    clients[client_id]['group_id'] = None
            save_json(CLIENTS_FILE, clients)
        
        save_json(GROUPS_FILE, groups)
        
        # Emit config update to all clients in this group
        for client_id in groups[group_id]['client_ids']:
            socketio.emit('config_update', {
                'client_id': client_id,
                'config': groups[group_id]['display_config']
            })
        
        return jsonify({'success': True, 'group': groups[group_id]})
    
    return jsonify({'success': False, 'message': 'Group not found'})

@app.route('/api/groups/<group_id>', methods=['DELETE'])
def delete_group(group_id):
    groups = load_json(GROUPS_FILE, {})
    
    if group_id in groups:
        # Remove group assignment from clients
        clients = load_json(CLIENTS_FILE, {})
        for client_id in clients:
            if clients[client_id].get('group_id') == group_id:
                clients[client_id]['group_id'] = None
        save_json(CLIENTS_FILE, clients)
        
        del groups[group_id]
        save_json(GROUPS_FILE, groups)
        log_activity('group_deleted', f'Group deleted: {group_id}')
        
        return jsonify({'success': True})
    
    return jsonify({'success': False, 'message': 'Group not found'})

# Media Library
@app.route('/api/media', methods=['GET'])
def get_media():
    media = load_json(MEDIA_FILE, [])
    return jsonify(media)

@app.route('/api/media/upload', methods=['POST'])
def upload_media():
    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No file provided'})
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'message': 'No file selected'})
    if not is_allowed_upload(file):
        return jsonify({'success': False, 'message': 'Dateityp nicht erlaubt'}), 400
    if not upload_content_matches(file):
        return jsonify({'success': False, 'message': 'Dateiinhalt passt nicht zum erlaubten Dateityp'}), 400
    
    filename = secure_filename(file.filename)
    if not filename:
        return jsonify({'success': False, 'message': 'Invalid filename'}), 400
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    unique_filename = f"{timestamp}_{filename}"
    filepath = safe_child_path(app.config['UPLOAD_FOLDER'], unique_filename)
    if not filepath:
        return jsonify({'success': False, 'message': 'Invalid upload path'}), 400
    
    file.save(filepath)
    
    media = load_json(MEDIA_FILE, [])
    media_item = {
        'id': hashlib.md5(unique_filename.encode()).hexdigest()[:12],
        'filename': filename,
        'stored_filename': unique_filename,
        'type': file.content_type,
        'uploaded': datetime.now().isoformat(),
        'url': f'/static/uploads/{unique_filename}'
    }
    media.append(media_item)
    save_json(MEDIA_FILE, media)
    
    log_activity('media_uploaded', f'Media uploaded: {filename}')
    
    return jsonify({'success': True, 'media': media_item})

@app.route('/api/media/<media_id>', methods=['DELETE'])
def delete_media(media_id):
    media = load_json(MEDIA_FILE, [])
    
    for item in media:
        if item['id'] == media_id:
            filepath = safe_child_path(app.config['UPLOAD_FOLDER'], item['stored_filename'])
            if filepath and filepath.exists():
                os.remove(filepath)
            
            media.remove(item)
            save_json(MEDIA_FILE, media)
            log_activity('media_deleted', f'Media deleted: {item["filename"]}')
            
            return jsonify({'success': True})
    
    return jsonify({'success': False, 'message': 'Media not found'})

# Links Library
@app.route('/api/links', methods=['GET'])
def get_links():
    links = load_json(LINKS_FILE, [])
    return jsonify(links)

@app.route('/api/links', methods=['POST'])
def add_link():
    data = request.get_json(silent=True) or {}
    links = load_json(LINKS_FILE, [])
    url = clean_text(data.get('url'), MAX_LINK_URL_LENGTH)
    if not is_safe_user_url(url):
        return jsonify({'success': False, 'message': 'Nur gueltige http/https URLs sind erlaubt'}), 400
    
    link_item = {
        'id': hashlib.sha256(url.encode()).hexdigest()[:12],
        'name': clean_text(data.get('name') or url),
        'url': url,
        'created': datetime.now().isoformat()
    }
    links.append(link_item)
    save_json(LINKS_FILE, links)
    
    log_activity('link_added', f'Link added: {link_item["name"]}')
    
    return jsonify({'success': True, 'link': link_item})

@app.route('/api/links/<link_id>', methods=['DELETE'])
def delete_link(link_id):
    links = load_json(LINKS_FILE, [])
    
    for item in links:
        if item['id'] == link_id:
            links.remove(item)
            save_json(LINKS_FILE, links)
            log_activity('link_deleted', f'Link deleted: {item["name"]}')
            return jsonify({'success': True})
    
    return jsonify({'success': False, 'message': 'Link not found'})

# Activity Log
ACTIVITY_SEARCH_LABELS = {
    'client_registered': 'neuer monitor verbunden client registriert',
    'client_deleted': 'monitor entfernt client geloescht gelöscht',
    'client_online': 'monitor wieder online heartbeat antwort',
    'client_offline': 'monitor offline kein kontakt',
    'heartbeat_requested': 'verbindung geprueft geprüft ping heartbeat',
    'heartbeats_requested': 'alle monitore geprueft geprüft pings heartbeat',
    'heartbeat_unreachable': 'monitor nicht erreichbar heartbeat keine antwort ping',
    'config_changed': 'anzeige geaendert geändert konfiguration display config',
    'group_config_changed': 'gruppenanzeige geaendert geändert gruppenkonfiguration',
    'group_changed': 'monitor gruppe geaendert geändert gewechselt',
    'media_uploaded': 'datei hochgeladen medien upload',
    'media_deleted': 'datei geloescht gelöscht medien',
    'link_added': 'link hinzugefuegt hinzugefügt url',
    'link_deleted': 'link geloescht gelöscht url',
    'screenshot_requested': 'neues bild angefordert screenshot',
    'screenshots_requested': 'bilder von allen angefordert screenshots',
    'screenshot_updated': 'bild vom monitor empfangen screenshot png',
    'display_fullscreen_requested': 'anzeige vollbild fullscreen chrome display',
    'power_hibernate_requested': 'ruhezustand gesendet standby sleep',
    'power_restart_requested': 'neustart gesendet restart reboot',
    'power_wake_requested': 'einschalten gesendet wake on lan wol magic packet',
    'power_schedule_saved': 'zeitplan gespeichert',
    'power_schedule_deleted': 'zeitplan geloescht gelöscht',
    'power_schedule_hibernate': 'geplanter ruhezustand',
    'power_schedule_restart': 'geplanter neustart',
    'power_schedule_wake': 'geplantes einschalten aufwecken',
    'group_power_hibernate': 'gruppe ruhezustand',
    'group_power_restart': 'gruppe neu gestartet',
    'group_power_wake': 'gruppe eingeschaltet aufgeweckt',
    'power_group_created': 'zeitplan gruppe erstellt',
    'power_group_updated': 'zeitplan gruppe aktualisiert',
    'power_group_deleted': 'zeitplan gruppe geloescht gelöscht',
    'power_group_schedule_hibernate': 'zeitplan gruppe ruhezustand',
    'power_group_schedule_restart': 'zeitplan gruppe neustart',
    'power_group_schedule_wake': 'zeitplan gruppe einschalten',
    'emergency_config_saved': 'alarm anzeige gespeichert feueralarm',
    'emergency_activated': 'alarm aktiviert feueralarm',
    'emergency_deactivated': 'alarm beendet deaktiviert feueralarm'
}

def safe_search_text(value):
    return str(value or '').strip().lower()

def activity_search_text(activity):
    if not isinstance(activity, dict):
        return ''
    activity_type = str(activity.get('type') or '')
    parts = [
        activity_type.replace('_', ' '),
        ACTIVITY_SEARCH_LABELS.get(activity_type, ''),
        activity.get('details'),
        activity.get('client_id'),
        activity.get('timestamp')
    ]
    return ' '.join(safe_search_text(part) for part in parts)

@app.route('/api/activity', methods=['GET'])
def get_activity():
    # Get pagination parameters
    page = int(request.args.get('page', 1))
    per_page = min(int(request.args.get('per_page', 50)), 50)
    search = safe_search_text(request.args.get('search'))
    activity_type = str(request.args.get('type') or '').strip()
    
    activities = load_json(ACTIVITY_FILE, [])
    # Reverse for newest first
    activities = list(reversed(activities))

    if activity_type:
        activities = [
            activity for activity in activities
            if isinstance(activity, dict) and activity.get('type') == activity_type
        ]

    if search:
        activities = [
            activity for activity in activities
            if search in activity_search_text(activity)
        ]
    
    # Calculate pagination
    total = len(activities)
    total_pages = (total + per_page - 1) // per_page  # Ceiling division
    start = (page - 1) * per_page
    end = start + per_page
    
    paginated_activities = activities[start:end]
    
    return jsonify({
        'activities': paginated_activities,
        'page': page,
        'per_page': per_page,
        'total': total,
        'total_pages': total_pages
    })

# Display page for clients
@app.route('/display')
def display_auto_page():
    if not is_logged_in() and not request_display_token():
        return Response('Authentifizierung erforderlich', status=401)
    requested_client_id = request.args.get('client_id', '').strip()
    clients = load_json(CLIENTS_FILE, {})

    if requested_client_id:
        if not is_logged_in() and not has_valid_display_token(requested_client_id):
            return Response('Authentifizierung erforderlich', status=401)
        return render_template('display.html', client_id=requested_client_id, display_token=request_display_token() if not is_logged_in() else '')

    remote_addr = request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip()
    for client_id, client in clients.items():
        if remote_addr in (client.get('ip'), client.get('remote_addr')):
            if not is_logged_in() and not has_valid_display_token(client_id):
                return Response('Authentifizierung erforderlich', status=401)
            return render_template('display.html', client_id=client_id, display_token=request_display_token() if not is_logged_in() else '')

    return render_template('display.html', client_id='unknown', display_token='')

@app.route('/display/<client_id>')
def display_page(client_id):
    if not is_logged_in() and not has_valid_display_token(client_id):
        return Response('Authentifizierung erforderlich', status=401)
    return render_template('display.html', client_id=client_id, display_token=request_display_token() if not is_logged_in() else '')

@app.route('/proxy')
def proxy_page():
    if os.environ.get('MONITOR_ENABLE_PROXY', '').lower() not in ('1', 'true', 'yes'):
        return Response('Proxy is disabled by default for security', status=403)
    target_url = request.args.get('url', '').strip()
    if not target_url:
        return Response('Missing url', status=400)
    if not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', target_url):
        target_url = 'https://' + target_url
    parsed = urlparse(target_url)
    if parsed.scheme not in ('http', 'https'):
        return Response('Only http and https URLs are supported', status=400)
    if parsed.netloc in (request.host, request.host.split(':')[0]) or parsed.hostname in ('localhost', '127.0.0.1', '::1'):
        return Response('Proxy loop blocked', status=400)
    if is_private_or_local_url(parsed):
        return Response('Private or local proxy targets are blocked', status=403)

    try:
        upstream = safe_proxy_get(
            target_url,
            headers={
                'User-Agent': request.headers.get(
                    'User-Agent',
                    'Mozilla/5.0 MonitorManagementWrapper/2.3'
                ),
                'Accept': request.headers.get('Accept', '*/*'),
                'Accept-Language': request.headers.get('Accept-Language', 'de-DE,de;q=0.9,en;q=0.8')
            }
        )
    except ValueError as error:
        return Response(str(error), status=403)
    except requests.RequestException as error:
        return Response(f'Proxy error: {error}', status=502)

    excluded_headers = {
        'content-encoding',
        'content-length',
        'transfer-encoding',
        'connection',
        'x-frame-options',
        'content-security-policy',
        'content-security-policy-report-only'
    }
    headers = [
        (name, value)
        for name, value in upstream.headers.items()
        if name.lower() not in excluded_headers
    ]
    content_type = upstream.headers.get('content-type', '')
    body = upstream.content

    if 'text/html' in content_type.lower():
        html = upstream.text
        base_url = upstream.url
        html = rewrite_proxy_html(html, base_url)
        bootstrap = proxy_bootstrap_script(base_url)
        if '<head' in html.lower():
            html = re.sub(
                r'(<head[^>]*>)',
                r'\1<base href="' + base_url + '">' + bootstrap,
                html,
                count=1,
                flags=re.IGNORECASE
            )
        else:
            html = f'<base href="{base_url}">{bootstrap}' + html
        body = html.encode(upstream.encoding or 'utf-8', errors='ignore')
        headers = [(name, value) for name, value in headers if name.lower() != 'content-type']
        headers.append(('content-type', 'text/html; charset=utf-8'))
    elif 'text/css' in content_type.lower():
        css = rewrite_proxy_html(upstream.text, upstream.url)
        body = css.encode(upstream.encoding or 'utf-8', errors='ignore')
        headers = [(name, value) for name, value in headers if name.lower() != 'content-type']
        headers.append(('content-type', 'text/css; charset=utf-8'))

    return Response(body, status=upstream.status_code, headers=headers)

# AnyDesk redirect page
@app.route('/anydesk/<anydesk_id>')
def anydesk_redirect(anydesk_id):
    return render_template('anydesk.html', anydesk_id=anydesk_id)

# WebSocket events
@socketio.on('connect')
def handle_connect(auth=None):
    if not is_logged_in() and not has_valid_socket_token(auth):
        print('WebSocket connection rejected')
        disconnect()
        return False
    print('Client connected')

@socketio.on('register_client')
def handle_register_client(data):
    if not is_logged_in() and not has_valid_socket_token({**(data or {}), 'role': (data or {}).get('role', 'client')}):
        disconnect()
        return
    client_id = data.get('client_id')
    print(f'Client {client_id} registered for WebSocket')

@socketio.on('request_config')
def handle_request_config(data):
    if not is_logged_in() and not has_valid_socket_token(data):
        disconnect()
        return
    client_id = data.get('client_id')
    clients = load_json(CLIENTS_FILE, {})
    
    if client_id in clients:
        emit('config_update', {
            'client_id': client_id,
            'config': get_effective_client_config(client_id, clients)
        })

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return "127.0.0.1"

def check_offline_clients():
    """Periodically check for clients that went offline and log it"""
    while True:
        socketio.sleep(300)  # Check every 5 minutes
        clients = load_json(CLIENTS_FILE, {})

        for client_id, client in clients.items():
            was_online = client.get('was_online', True)
            is_online_now = is_client_online(client.get('last_seen'))

            if was_online and not is_online_now:
                log_activity('client_offline', f'Client went offline: {client_id}', client_id)
                clients[client_id]['was_online'] = False
                clients[client_id]['reachability_status'] = 'offline'
                save_json(CLIENTS_FILE, clients)
                socketio.emit('client_status_updated', {
                    'client_id': client_id,
                    'status': 'offline',
                    'last_seen': client.get('last_seen')
                })
            elif not was_online and is_online_now:
                clients[client_id]['was_online'] = True
                save_json(CLIENTS_FILE, clients)

def check_power_schedules():
    """Run daily hibernate and WOL schedules once per minute."""
    while True:
        now = datetime.now()
        current_time = now.strftime('%H:%M')
        today_key = now.strftime('%Y-%m-%d')
        current_day = now.weekday()
        schedules = load_json(POWER_SCHEDULES_FILE, {})
        power_groups_data = load_json(POWER_GROUPS_FILE, {})
        clients = load_json(CLIENTS_FILE, {})
        changed = False
        overridden_client_ids = set()

        for group_id, power_group in power_groups_data.items():
            schedule = power_group.get('schedule', {})
            if not schedule.get('enabled'):
                continue
            days = schedule.get('days', [])
            if days and current_day not in days:
                continue
            client_ids = power_group.get('client_ids', [])
            overridden_client_ids.update(client_ids)

            if schedule.get('hibernate_time') == current_time and schedule.get('last_hibernate_run') != today_key:
                for client_id in client_ids:
                    if client_id in clients:
                        socketio.emit('power_command', {'client_id': client_id, 'action': 'hibernate'})
                        log_activity('power_group_schedule_hibernate', f'Scheduled power group hibernate sent for client: {client_id}', client_id)
                schedule['last_hibernate_run'] = today_key
                changed = True

            if schedule.get('restart_time') == current_time and schedule.get('last_restart_run') != today_key:
                for client_id in client_ids:
                    if client_id in clients:
                        socketio.emit('power_command', {'client_id': client_id, 'action': 'restart'})
                        log_activity('power_group_schedule_restart', f'Scheduled power group restart sent for client: {client_id}', client_id)
                schedule['last_restart_run'] = today_key
                changed = True

            if schedule.get('wake_time') == current_time and schedule.get('last_wake_run') != today_key:
                for client_id in client_ids:
                    client = clients.get(client_id)
                    if client:
                        socketio.emit('power_command', {'client_id': client_id, 'action': 'wake_notice'})
                        success, message = send_magic_packet(client.get('mac_address'), client.get('ip'))
                        log_activity('power_group_schedule_wake', f'Scheduled power group wake sent for client: {client_id}: {message}', client_id)
                schedule['last_wake_run'] = today_key
                changed = True

        for client_id, schedule in schedules.items():
            if client_id in overridden_client_ids:
                continue
            if not schedule.get('enabled'):
                continue
            client = clients.get(client_id)
            if not client:
                continue

            if schedule.get('hibernate_time') == current_time and schedule.get('last_hibernate_run') != today_key:
                socketio.emit('power_command', {'client_id': client_id, 'action': 'hibernate'})
                schedule['last_hibernate_run'] = today_key
                changed = True
                log_activity('power_schedule_hibernate', f'Scheduled hibernate sent for client: {client_id}', client_id)

            if schedule.get('restart_time') == current_time and schedule.get('last_restart_run') != today_key:
                socketio.emit('power_command', {'client_id': client_id, 'action': 'restart'})
                schedule['last_restart_run'] = today_key
                changed = True
                log_activity('power_schedule_restart', f'Scheduled restart sent for client: {client_id}', client_id)

            if schedule.get('wake_time') == current_time and schedule.get('last_wake_run') != today_key:
                socketio.emit('power_command', {'client_id': client_id, 'action': 'wake_notice'})
                success, message = send_magic_packet(client.get('mac_address'), client.get('ip'))
                schedule['last_wake_run'] = today_key
                changed = True
                log_activity('power_schedule_wake', f'Scheduled wake sent for client: {client_id}: {message}', client_id)

        if changed:
            save_json(POWER_SCHEDULES_FILE, schedules)
            save_json(POWER_GROUPS_FILE, power_groups_data)

        socketio.sleep(30)

def request_periodic_heartbeats():
    """Ask all registered clients for a heartbeat every 30 minutes."""
    while True:
        socketio.sleep(HEARTBEAT_REQUEST_INTERVAL_SECONDS)
        clients = load_json(CLIENTS_FILE, {})
        for client_id in clients:
            socketio.emit('heartbeat_request', {'client_id': client_id})

if __name__ == '__main__':
    local_ip = get_local_ip()
    print(f"\n{'='*60}")
    print(f"Pentagon Monitore Server Starting")
    print(f"{'='*60}")
    print(f"Local Access:   http://127.0.0.1:5000")
    print(f"Network Access: http://{local_ip}:5000")
    print(f"{'='*60}\n")
    
    # Start background tasks inside SocketIO's async model.
    socketio.start_background_task(check_offline_clients)
    socketio.start_background_task(check_power_schedules)
    socketio.start_background_task(request_periodic_heartbeats)

    try:
        socketio.run(app, host='0.0.0.0', port=5000, debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
    except KeyboardInterrupt:
        print("\nServer wurde beendet.")



