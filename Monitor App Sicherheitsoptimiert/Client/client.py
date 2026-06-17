import requests
import time
import platform
import socket
import base64
import json
from datetime import datetime
from PIL import ImageGrab
import io
import sys
import os
from pathlib import Path
import socketio
import uuid
import subprocess
import threading
import re
import secrets
import shutil

# Copyright Christian Meister 2026

# Configuration
SERVER_URL = 'http://192.168.57.108:5000'  # Change this to your server IP
SCREENSHOT_INTERVAL = 1800  # 30 minutes in seconds
HEARTBEAT_INTERVAL = 1800  # 30 minutes in seconds
WOL_LISTEN_PORTS = (9, 7)

def load_metadata_key():
    env_key = os.environ.get('MONITOR_METADATA_KEY')
    if env_key:
        return env_key
    key_file = Path(__file__).with_name('metadata_key.txt')
    if key_file.exists():
        file_key = key_file.read_text(encoding='utf-8').strip()
        if file_key:
            return file_key
    new_key = secrets.token_urlsafe(32)
    key_file.write_text(new_key, encoding='utf-8')
    return new_key

METADATA_KEY = load_metadata_key()

def load_client_api_token():
    env_token = os.environ.get('MONITOR_CLIENT_API_TOKEN')
    if env_token:
        return env_token.strip()
    token_file = Path(__file__).with_name('client_api_token.txt')
    if token_file.exists():
        file_token = token_file.read_text(encoding='utf-8').strip()
        if file_token:
            return file_token
    new_token = secrets.token_urlsafe(48)
    token_file.write_text(new_token, encoding='utf-8')
    return new_token

CLIENT_API_TOKEN = load_client_api_token()
CLIENT_TOKEN_FILE = Path(__file__).with_name('assigned_client_token.txt')
DISPLAY_TOKEN_FILE = Path(__file__).with_name('assigned_display_token.txt')

def read_token_file(path):
    if path.exists():
        value = path.read_text(encoding='utf-8').strip()
        if value:
            return value
    return ''

def write_token_file(path, value):
    if value:
        path.write_text(value.strip(), encoding='utf-8')

def normalize_server_url(value):
    value = value.strip()
    if not value:
        return SERVER_URL
    if not value.startswith(('http://', 'https://')):
        value = f"http://{value}"
    value = value.rstrip('/')
    host = value.split('//', 1)[-1]
    if ':' not in host:
        value = f"{value}:5000"
    return value

def load_server_url():
    config_file = Path(__file__).with_name('server_url.txt')
    if config_file.exists():
        return normalize_server_url(config_file.read_text(encoding='utf-8'))
    return normalize_server_url(SERVER_URL)

def xor_crypt_to_text(value, key=METADATA_KEY):
    value_bytes = value.encode('utf-8')
    key_bytes = key.encode('utf-8') or b'monitor-management'
    encrypted = bytes(
        byte ^ key_bytes[index % len(key_bytes)]
        for index, byte in enumerate(value_bytes)
    )
    return base64.urlsafe_b64encode(encrypted).decode('ascii')

class MonitorClient:
    def __init__(self, server_url):
        self.server_url = server_url
        self.primary_mac_address = self.detect_primary_mac_address()
        self.client_id = self.get_client_id()
        self.hostname = socket.gethostname()
        self.anydesk_id = self.get_anydesk_id()
        self.client_api_token = read_token_file(CLIENT_TOKEN_FILE) or CLIENT_API_TOKEN
        self.display_token = read_token_file(DISPLAY_TOKEN_FILE)
        self.current_config = None
        self.sio = socketio.Client(reconnection=True, reconnection_attempts=0, reconnection_delay=5)
        self.websocket_connecting = False
        self.setup_socketio()

    def auth_headers(self):
        return {'X-Client-Token': self.client_api_token}

    def bootstrap_auth_headers(self):
        return {'X-Client-Token': CLIENT_API_TOKEN}
        
    def get_client_id(self):
        """Generate unique client ID based on machine"""
        hostname = socket.gethostname()
        mac = self.get_mac_address().replace(':', '')[-8:]
        return f"{hostname}_{mac}"

    def get_mac_address(self):
        """Return the primary MAC address in WOL-friendly format."""
        if self.primary_mac_address:
            return self.primary_mac_address
        self.primary_mac_address = self.detect_primary_mac_address()
        if self.primary_mac_address:
            return self.primary_mac_address
        mac_hex = f"{uuid.getnode():012X}"
        return ':'.join(mac_hex[index:index + 2] for index in range(0, 12, 2))

    def normalize_mac_address(self, value):
        """Normalize a MAC address and reject placeholder or multicast values."""
        if not value:
            return None
        mac_hex = ''.join(char for char in str(value).upper() if char in '0123456789ABCDEF')
        if len(mac_hex) != 12 or mac_hex == '000000000000' or mac_hex == 'FFFFFFFFFFFF':
            return None
        first_octet = int(mac_hex[:2], 16)
        if first_octet & 1:
            return None
        return ':'.join(mac_hex[index:index + 2] for index in range(0, 12, 2))

    def detect_primary_mac_address(self):
        """Find the MAC address of the adapter that owns the active local IP."""
        local_ip = self.get_local_ip()
        if platform.system() == 'Windows':
            mac = self.get_windows_mac_for_ip(local_ip)
            if mac:
                return mac
        else:
            mac = self.get_unix_mac_for_ip(local_ip)
            if mac:
                return mac
        return None

    def get_windows_mac_for_ip(self, local_ip):
        try:
            output = subprocess.check_output(
                ['ipconfig', '/all'],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding='utf-8',
                errors='ignore'
            )
        except Exception:
            return None

        adapter_blocks = []
        current_block = []
        for line in output.splitlines():
            if line and not line.startswith((' ', '\t')) and current_block:
                adapter_blocks.append('\n'.join(current_block))
                current_block = [line]
            else:
                current_block.append(line)
        if current_block:
            adapter_blocks.append('\n'.join(current_block))

        mac_pattern = re.compile(r'([0-9A-Fa-f]{2}(?:[-:][0-9A-Fa-f]{2}){5})')
        for block in adapter_blocks:
            if local_ip not in block:
                continue
            match = mac_pattern.search(block)
            mac = self.normalize_mac_address(match.group(1) if match else None)
            if mac:
                return mac
        return None

    def get_unix_mac_for_ip(self, local_ip):
        try:
            addr_output = subprocess.check_output(
                ['ip', '-o', '-4', 'addr', 'show'],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding='utf-8',
                errors='ignore'
            )
            interface = None
            for line in addr_output.splitlines():
                if f' {local_ip}/' in line:
                    parts = line.split()
                    if len(parts) >= 2:
                        interface = parts[1]
                    break
            if not interface:
                return None

            link_output = subprocess.check_output(
                ['ip', '-o', 'link', 'show', interface],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding='utf-8',
                errors='ignore'
            )
            match = re.search(r'link/ether\s+([0-9A-Fa-f:]{17})', link_output)
            return self.normalize_mac_address(match.group(1) if match else None)
        except Exception:
            return None

    def get_local_ip(self):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ip_socket:
                ip_socket.connect(('8.8.8.8', 80))
                return ip_socket.getsockname()[0]
        except:
            return socket.gethostbyname(socket.gethostname())

    def get_encrypted_metadata(self):
        metadata = {
            'mac_address': self.get_mac_address(),
            'ip_address': self.get_local_ip(),
            'platform': platform.platform()
        }
        return xor_crypt_to_text(json.dumps(metadata))
    
    def get_anydesk_id(self):
        """Try to get AnyDesk ID automatically"""
        try:
            # Windows
            if platform.system() == 'Windows':
                import winreg
                registry_locations = [
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\AnyDesk"),
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\AnyDesk"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\AnyDesk")
                ]
                value_names = ["ad.anynet.id", "ClientID", "Alias"]
                for root, path in registry_locations:
                    try:
                        key = winreg.OpenKey(root, path, 0, winreg.KEY_READ)
                        for value_name in value_names:
                            try:
                                anydesk_id, _ = winreg.QueryValueEx(key, value_name)
                                if anydesk_id:
                                    winreg.CloseKey(key)
                                    return str(anydesk_id).strip()
                            except:
                                pass
                        winreg.CloseKey(key)
                    except:
                        pass
        except:
            pass
        return ""
    
    def setup_socketio(self):
        """Setup WebSocket event handlers"""
        @self.sio.on('connect')
        def on_connect():
            self.websocket_connecting = False
            print('âœ… WebSocket connected')
            self.sio.emit('register_client', {
                'client_id': self.client_id,
                'token': self.client_api_token,
                'role': 'client'
            })
        
        @self.sio.on('disconnect')
        def on_disconnect():
            self.websocket_connecting = False
            print('âŒ WebSocket disconnected')
        
        @self.sio.on('screenshot_request')
        def on_screenshot_request(data):
            if data.get('client_id') == self.client_id:
                print('ðŸ“¸ Screenshot request received via WebSocket')
                self.send_screenshot()

        @self.sio.on('heartbeat_request')
        def on_heartbeat_request(data):
            if data.get('client_id') == self.client_id:
                print('Heartbeat request received via WebSocket')
                self.send_heartbeat()
        
        @self.sio.on('config_update')
        def on_config_update(data):
            if data.get('client_id') == self.client_id:
                print('ðŸ”„ Config update received via WebSocket')
                new_config = data.get('config')
                if new_config != self.current_config:
                    self.current_config = new_config
                    self.apply_config()

        @self.sio.on('power_command')
        def on_power_command(data):
            if data.get('client_id') == self.client_id:
                action = data.get('action')
                print(f'Power command received: {action}')
                if action == 'hibernate':
                    self.hibernate()
                elif action == 'restart':
                    self.restart()
                elif action == 'wake_notice':
                    print('Magic Packet vom Server angekÃ¼ndigt')

        @self.sio.on('display_command')
        def on_display_command(data):
            if data.get('client_id') == self.client_id:
                action = data.get('action')
                print(f'Display command received: {action}')
                if action == 'open_fullscreen':
                    self.open_display_fullscreen()
    
    def connect_websocket(self):
        """Connect to WebSocket server"""
        if self.sio.connected or self.websocket_connecting:
            return self.sio.connected
        try:
            self.websocket_connecting = True
            self.sio.connect(
                self.server_url,
                transports=['polling'],
                auth={'token': self.client_api_token, 'client_id': self.client_id, 'role': 'client'},
                wait_timeout=10
            )
            return True
        except Exception as e:
            self.websocket_connecting = False
            try:
                self.sio.disconnect()
            except:
                pass
            print(f'âŒ WebSocket connection error: {e}')
        return False

    def start_wol_listener(self):
        """Log incoming Magic Packets while the client is awake."""
        def listen(port):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_socket:
                    udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    udp_socket.bind(('', port))
                    while True:
                        packet, address = udp_socket.recvfrom(2048)
                        if self.is_magic_packet_for_this_client(packet):
                            print(f"Magic Packet erhalten von {address[0]}:{address[1]} auf Port {port}")
            except Exception as e:
                print(f"WOL listener on port {port} not active: {e}")

        for port in WOL_LISTEN_PORTS:
            thread = threading.Thread(target=listen, args=(port,), daemon=True)
            thread.start()

    def is_magic_packet_for_this_client(self, packet):
        mac_bytes = bytes.fromhex(self.get_mac_address().replace(':', ''))
        return len(packet) >= 102 and packet[:6] == b'\xff' * 6 and mac_bytes * 16 in packet
    
    def register(self):
        """Register with server"""
        try:
            response = requests.post(
                f"{self.server_url}/api/client/register",
                json={
                    'client_id': self.client_id,
                    'hostname': self.hostname,
                    'anydesk_id': self.anydesk_id,
                    'mac_address': self.get_mac_address(),
                    'ip_address': self.get_local_ip(),
                    'platform': platform.platform(),
                    'encrypted_metadata': self.get_encrypted_metadata()
                },
                headers=self.auth_headers(),
                timeout=10
            )
            if response.status_code == 401 and self.client_api_token != CLIENT_API_TOKEN:
                response = requests.post(
                    f"{self.server_url}/api/client/register",
                    json={
                        'client_id': self.client_id,
                        'hostname': self.hostname,
                        'anydesk_id': self.anydesk_id,
                        'mac_address': self.get_mac_address(),
                        'ip_address': self.get_local_ip(),
                        'platform': platform.platform(),
                        'encrypted_metadata': self.get_encrypted_metadata()
                    },
                    headers=self.bootstrap_auth_headers(),
                    timeout=10
                )
            
            if response.status_code == 200:
                data = response.json()
                self.update_assigned_tokens(data)
                self.current_config = data.get('config')
                print(f"âœ… Registered as: {self.client_id}")
                return True
            else:
                print(f"âŒ Registration failed: {response.status_code}")
                return False
        except Exception as e:
            print(f"âŒ Registration error: {e}")
            return False
    
    def send_screenshot(self):
        """Capture and send screenshot"""
        try:
            # Capture screenshot
            screenshot = ImageGrab.grab()
            
            # Convert to base64
            buffer = io.BytesIO()
            screenshot.save(buffer, format='PNG')
            img_str = base64.b64encode(buffer.getvalue()).decode()
            
            # Send to server
            response = requests.post(
                f"{self.server_url}/api/client/{self.client_id}/screenshot",
                json={'screenshot': f'data:image/png;base64,{img_str}'},
                headers=self.auth_headers(),
                timeout=10
            )
            
            if response.status_code == 200:
                print(f"ðŸ“¸ Screenshot sent at {datetime.now().strftime('%H:%M:%S')}")
                return True
            else:
                print(f"âŒ Screenshot upload failed: {response.status_code}")
                return False
        except Exception as e:
            print(f"âŒ Screenshot error: {e}")
            return False
    
    def get_config(self):
        """Get display configuration from server"""
        try:
            response = requests.get(
                f"{self.server_url}/api/client/{self.client_id}/config",
                headers=self.auth_headers(),
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get('success'):
                    new_config = data.get('config')
                    
                    # Check if config changed
                    if new_config != self.current_config:
                        self.current_config = new_config
                        self.apply_config()
                        print(f"ðŸ”„ Config updated: {new_config.get('type')}")
                    
                    return True
        except Exception as e:
            print(f"âŒ Config fetch error: {e}")
        
        return False

    def get_display_url(self):
        token_part = f"?display_token={self.display_token}" if self.display_token else ""
        return f"{self.server_url}/display/{self.client_id}{token_part}"

    def update_assigned_tokens(self, data):
        client_token = data.get('client_token')
        display_token = data.get('display_token')
        if client_token:
            self.client_api_token = client_token
            write_token_file(CLIENT_TOKEN_FILE, client_token)
        if display_token:
            self.display_token = display_token
            write_token_file(DISPLAY_TOKEN_FILE, display_token)

    def find_chrome_executable(self):
        """Find Chrome or Chromium on the local machine."""
        if platform.system() == 'Windows':
            candidates = [
                os.path.join(os.environ.get('PROGRAMFILES', ''), 'Google', 'Chrome', 'Application', 'chrome.exe'),
                os.path.join(os.environ.get('PROGRAMFILES(X86)', ''), 'Google', 'Chrome', 'Application', 'chrome.exe'),
                os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Google', 'Chrome', 'Application', 'chrome.exe')
            ]
            for candidate in candidates:
                if candidate and os.path.exists(candidate):
                    return candidate
            return 'chrome.exe'

        if platform.system() == 'Darwin':
            candidate = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
            if os.path.exists(candidate):
                return candidate
            return 'google-chrome'

        for candidate in ('google-chrome', 'google-chrome-stable', 'chromium-browser', 'chromium'):
            if shutil.which(candidate):
                return candidate
        return 'google-chrome'

    def get_chrome_display_profile_dir(self):
        """Use a separate Chrome profile so fullscreen flags are not ignored by an existing Chrome session."""
        if platform.system() == 'Windows':
            base_dir = os.environ.get('LOCALAPPDATA') or str(Path.home())
            return os.path.join(base_dir, 'MonitorClient', 'ChromeDisplayProfile')
        return str(Path.home() / '.monitor-client-chrome-display')

    def open_display_fullscreen(self):
        """Open this client's display URL in normal Chrome fullscreen mode."""
        try:
            chrome_path = self.find_chrome_executable()
            profile_dir = self.get_chrome_display_profile_dir()
            os.makedirs(profile_dir, exist_ok=True)
            subprocess.Popen([
                chrome_path,
                f'--user-data-dir={profile_dir}',
                '--start-fullscreen',
                '--no-first-run',
                self.get_display_url()
            ])
            print(f'Chrome fullscreen display opened: {self.get_display_url()}')
            return True
        except Exception as e:
            print(f'Chrome fullscreen display command failed: {e}')
            return False

    def apply_config(self):
        """Apply display configuration"""
        if not self.current_config:
            return

        content = self.current_config.get('content')
        has_playlist = any(
            isinstance(self.current_config.get(key), list)
            for key in ('slides', 'items', 'playlist')
        )

        if (not content or str(content).strip().lower() == 'about:blank') and not has_playlist:
            print("No display content configured")
            return

        print(f"Display URL: {self.get_display_url()}")
        return

    def hibernate(self):
        """Send this computer into hibernate mode."""
        try:
            if platform.system() == 'Windows':
                subprocess.Popen(['shutdown', '/h'])
            elif platform.system() == 'Linux':
                subprocess.Popen(['systemctl', 'hibernate'])
            elif platform.system() == 'Darwin':
                subprocess.Popen(['pmset', 'sleepnow'])
            print('Hibernate command executed')
            return True
        except Exception as e:
            print(f'Hibernate command failed: {e}')
            return False

    def restart(self):
        """Restart this computer."""
        try:
            if platform.system() == 'Windows':
                subprocess.Popen(['shutdown', '/r', '/t', '0'])
            elif platform.system() == 'Linux':
                subprocess.Popen(['systemctl', 'reboot'])
            elif platform.system() == 'Darwin':
                subprocess.Popen(['osascript', '-e', 'tell app "System Events" to restart'])
            print('Restart command executed')
            return True
        except Exception as e:
            print(f'Restart command failed: {e}')
            return False

    def send_heartbeat(self):
        """Send heartbeat to server"""
        try:
            response = requests.post(
                f"{self.server_url}/api/client/register",
                json={
                    'client_id': self.client_id,
                    'hostname': self.hostname,
                    'anydesk_id': self.anydesk_id,
                    'mac_address': self.get_mac_address(),
                    'ip_address': self.get_local_ip(),
                    'platform': platform.platform(),
                    'encrypted_metadata': self.get_encrypted_metadata()
                },
                headers=self.auth_headers(),
                timeout=10
            )
            
            if response.status_code == 200:
                self.update_assigned_tokens(response.json())
                print(f"ðŸ’“ Heartbeat sent at {datetime.now().strftime('%H:%M:%S')}")
                return True
            if response.status_code == 401:
                return self.register()
        except Exception as e:
            print(f"âŒ Heartbeat error: {e}")
        
        return False
    
    def run(self):
        """Main client loop"""
        print(f"\n{'='*60}")
        print(f"ðŸ–¥ï¸  Monitor Client Starting")
        print(f"{'='*60}")
        print(f"Client ID: {self.client_id}")
        print(f"Hostname:  {self.hostname}")
        print(f"Server:    {self.server_url}")
        print(f"Display:   {self.get_display_url()}")
        print(f"{'='*60}\n")
        
        # Initial registration. Keep retrying because Windows clients can boot
        # faster than the server or network.
        while not self.register():
            print("Server not reachable yet. Retrying in 10 seconds...")
            time.sleep(10)
        
        # Connect WebSocket
        self.connect_websocket()
        self.start_wol_listener()
        
        last_screenshot = 0
        last_heartbeat = 0
        last_websocket_check = 0
        
        print("âœ… Client running. Press Ctrl+C to stop.\n")
        
        try:
            while True:
                current_time = time.time()
                
                # Send screenshot
                if current_time - last_screenshot >= SCREENSHOT_INTERVAL:
                    self.send_screenshot()
                    last_screenshot = current_time
                
                # Send heartbeat
                if current_time - last_heartbeat >= HEARTBEAT_INTERVAL:
                    self.send_heartbeat()
                    last_heartbeat = current_time
                
                # Check WebSocket connection every 30 seconds
                if current_time - last_websocket_check >= 30:
                    if not self.sio.connected and not self.websocket_connecting:
                        print("ðŸ”„ Reconnecting WebSocket...")
                        self.connect_websocket()
                    last_websocket_check = current_time
                
                time.sleep(5)
                
        except KeyboardInterrupt:
            print("\n\nðŸ‘‹ Client stopped by user")
            if self.sio.connected:
                self.sio.disconnect()
        except Exception as e:
            print(f"\n\nâŒ Client error: {e}")
            if self.sio.connected:
                self.sio.disconnect()

if __name__ == '__main__':
    # Get server URL from command line or use default
    if len(sys.argv) > 1:
        SERVER_URL = normalize_server_url(sys.argv[1])
    else:
        SERVER_URL = load_server_url()
    
    client = MonitorClient(SERVER_URL)
    client.run()
