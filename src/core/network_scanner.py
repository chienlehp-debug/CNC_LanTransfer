# -*- coding: utf-8 -*-
"""
Network Scanner: Tự động quét và phát hiện các máy CNC trên mạng nội bộ (mạng LAN / Wifi).
Hỗ trợ phát hiện các dòng máy CNC:
- Máy CNC LNC Controller (Cổng 2100 / 502)
- Máy CNC Shanlong / Weihong / Syntec / DSP (Cổng 21)
- Máy CNC dùng máy tính Windows NCStudio / Mach3 (Cổng 445)
"""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


class NetworkScanner:
    def __init__(self, timeout=0.35, max_workers=70):
        self.timeout = timeout
        self.max_workers = max_workers

    @staticmethod
    def get_local_ip():
        """Lấy địa chỉ IP mạng nội bộ của máy tính hiện tại."""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        except Exception:
            ip = "127.0.0.1"
        finally:
            s.close()
        return ip

    @staticmethod
    def get_default_subnet():
        local_ip = NetworkScanner.get_local_ip()
        parts = local_ip.split(".")
        if len(parts) == 4 and parts[0] != "127":
            return f"{parts[0]}.{parts[1]}.{parts[2]}"
        return "192.168.1"

    def check_port(self, ip, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            if sock.connect_ex((ip, port)) == 0:
                return True
        except Exception:
            pass
        finally:
            sock.close()
        return False

    def grab_banner(self, ip, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        banner = ""
        try:
            sock.connect((ip, port))
            data = sock.recv(1024)
            banner = data.decode("latin1", errors="ignore").strip()
        except Exception:
            banner = ""
        finally:
            sock.close()
        return banner

    def resolve_hostname(self, ip):
        try:
            host_info = socket.gethostbyaddr(ip)
            return host_info[0]
        except Exception:
            return ""

    def scan_subnet(self, subnet_prefix=None, ports=None, progress_callback=None, cancel_event=None):
        if not subnet_prefix:
            subnet_prefix = self.get_default_subnet()

        # Quét các cổng đặc trưng của máy CNC công nghiệp:
        # 5555: LNC Controller socket nhị phân
        # 21: Shanlong / Weihong / Syntec / DSP / LNC FTP
        # 2100: LNC CNC Controller vsFTPd
        # 502: Modbus TCP (CNC Controllers)
        # 445: Windows PC CNC (NCStudio / Mach3 / Syntec SMB)
        if not ports:
            ports = [5555, 21, 2100, 502, 445]

        total_ips = 254
        found_devices = []
        scanned_count = 0
        lock = threading.Lock()

        def scan_single_ip(last_octet):
            if cancel_event and cancel_event.is_set():
                return None

            ip = f"{subnet_prefix}.{last_octet}"
            open_ports = []
            for p in ports:
                if self.check_port(ip, p):
                    open_ports.append(p)

            res = None
            if open_ports:
                # Ưu tiên nhận diện máy CNC công nghiệp trước
                if 5555 in open_ports:
                    res = {
                        "ip": ip,
                        "port": 5555,
                        "protocol": "lnc",
                        "name": f"Máy CNC LNC ({ip})",
                        "banner": "LNC Controller (Port 5555)",
                        "remote_folder": "/",
                        "username": "1111",
                        "password": "1111",
                        "is_cnc": True
                    }
                elif 21 in open_ports:
                    banner = self.grab_banner(ip, 21)
                    name_guess = self._guess_cnc_name(ip, banner)
                    res = {
                        "ip": ip,
                        "port": 21,
                        "protocol": "ftp",
                        "name": name_guess,
                        "banner": f"Máy CNC FTP ({banner})",
                        "remote_folder": "/",
                        "username": "1111",
                        "password": "1111",
                        "is_cnc": True
                    }
                elif 2100 in open_ports or (502 in open_ports and 445 not in open_ports):
                    # Đây chính là máy CNC LNC Controller qua FTP 2100!
                    banner = self.grab_banner(ip, 2100) if 2100 in open_ports else "LNC Controller (Modbus 502)"
                    res = {
                        "ip": ip,
                        "port": 2100 if 2100 in open_ports else 502,
                        "protocol": "ftp",
                        "name": f"Máy Cắt CNC LNC ({ip})",
                        "banner": f"LNC Controller [vsFTPd 2100/502] ({banner})",
                        "remote_folder": "/",
                        "username": "1111",
                        "password": "1111",
                        "is_cnc": True
                    }
                elif 445 in open_ports:
                    hostname = self.resolve_hostname(ip)
                    name_guess = hostname if hostname else f"PC-LAN ({ip})"
                    res = {
                        "ip": ip,
                        "port": 445,
                        "protocol": "smb",
                        "name": f"Máy Tính Mạng [{name_guess}]",
                        "banner": f"Windows Share ({hostname})",
                        "remote_folder": "GCode",
                        "username": "",
                        "is_cnc": False
                    }

            return ip, res

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [executor.submit(scan_single_ip, i) for i in range(1, total_ips + 1)]
            for fut in as_completed(futures):
                if cancel_event and cancel_event.is_set():
                    break
                try:
                    ip, device = fut.result()
                    with lock:
                        scanned_count += 1
                        if device:
                            # Đưa máy CNC lên đầu danh sách
                            if device.get("is_cnc"):
                                found_devices.insert(0, device)
                            else:
                                found_devices.append(device)
                        if progress_callback:
                            progress_callback(scanned_count, total_ips, ip, list(found_devices))
                except Exception:
                    pass

        return found_devices

    def _guess_cnc_name(self, ip, banner):
        b_lower = banner.lower()
        if "shanlong" in b_lower:
            return f"Máy CNC Shanlong ({ip})"
        elif "weihong" in b_lower:
            return f"Máy CNC Weihong ({ip})"
        elif "syntec" in b_lower:
            return f"Máy CNC Syntec ({ip})"
        elif "dsp" in b_lower or "richauto" in b_lower:
            return f"Máy CNC DSP Controller ({ip})"
        elif "lnc" in b_lower:
            return f"Máy CNC LNC Controller ({ip})"
        else:
            return f"Máy CNC FTP ({ip})"
