# -*- coding: utf-8 -*-
"""
Config Manager: Quản lý cấu hình danh sách máy CNC và cài đặt hệ thống.
"""

import json
import os
from pathlib import Path

import sys

def get_app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent

DEFAULT_CONFIG_PATH = get_app_dir() / "config" / "cnc_machines.json"

DEFAULT_THICKNESS_KEYWORDS = [
    {"keyword": "17.5MM", "thickness": 17.0},
    {"keyword": "6.5MM", "thickness": 6.0},
]

DEFAULT_CONFIG_DATA = {
    "default_machine": "cnc_01",
    "machines": [
        {
            "id": "cnc_01",
            "name": "Máy CNC LNC (192.168.1.145)",
            "protocol": "lnc",
            "host": "192.168.1.145",
            "port": 5555,
            "username": "1111",
            "password": "1111",
            "remote_folder": "/",
            "timeout": 5,
            "is_active": True
        }
    ],
    "settings": {
        "auto_watch": False,
        "watch_folder": "C:/NC_Output",
        "play_sound": True,
        "theme": "dark",
        "language": "vi",
        "preserve_folder_structure": True,
        "last_pc_dir": "",
        "thickness_keywords": list(DEFAULT_THICKNESS_KEYWORDS),
        "default_thickness": None
    }
}


class ConfigManager:
    def __init__(self, config_path=None):
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self.data = {}
        self.load()

    def load(self):
        """Đọc file cấu hình JSON, nếu chưa có thì khởi tạo cấu hình mặc định."""
        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    self.data = json.load(f)
                return
            except Exception as e:
                print(f"[ConfigManager] Lỗi đọc config: {e}. Sử dụng cấu hình mặc định.")
        
        self.data = DEFAULT_CONFIG_DATA.copy()
        self.save()

    def save(self):
        """Lưu cấu hình hiện tại vào file JSON."""
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"[ConfigManager] Lỗi lưu config: {e}")
            return False

    def get_machines(self):
        return self.data.get("machines", [])

    def get_machine(self, machine_id):
        for m in self.get_machines():
            if m.get("id") == machine_id:
                return m
        return None

    def get_active_machine(self):
        active_id = self.data.get("default_machine")
        m = self.get_machine(active_id)
        if m:
            return m
        machines = self.get_machines()
        return machines[0] if machines else None

    def set_active_machine(self, machine_id):
        if self.get_machine(machine_id):
            self.data["default_machine"] = machine_id
            self.save()
            return True
        return False

    def add_or_update_machine(self, machine_dict):
        m_id = machine_dict.get("id")
        if not m_id:
            m_id = f"cnc_{int(os.times().elapsed * 1000)}"
            machine_dict["id"] = m_id

        machines = self.get_machines()
        updated = False
        for i, m in enumerate(machines):
            if m.get("id") == m_id:
                machines[i] = machine_dict
                updated = True
                break

        if not updated:
            machines.append(machine_dict)

        self.data["machines"] = machines
        if not self.data.get("default_machine"):
            self.data["default_machine"] = m_id
        self.save()
        return m_id

    def delete_machine(self, machine_id):
        machines = [m for m in self.get_machines() if m.get("id") != machine_id]
        self.data["machines"] = machines
        if self.data.get("default_machine") == machine_id:
            self.data["default_machine"] = machines[0]["id"] if machines else None
        self.save()
        return True

    def get_settings(self):
        return self.data.get("settings", {})

    def update_settings(self, new_settings):
        curr = self.data.get("settings", {})
        curr.update(new_settings)
        self.data["settings"] = curr
        self.save()

    def get_last_pc_dir(self):
        """Lấy đường dẫn thư mục làm việc trên PC lần cuối sử dụng."""
        return self.get_settings().get("last_pc_dir", "")

    def set_last_pc_dir(self, dir_path):
        """Lưu đường dẫn thư mục làm việc trên PC lần cuối sử dụng (chỉ ghi đĩa khi thay đổi)."""
        s = str(dir_path)
        if self.get_last_pc_dir() != s:
            self.update_settings({"last_pc_dir": s})

    def get_thickness_keywords(self):
        """Lấy danh sách quy tắc nhận diện độ dày ván theo từ khóa trong tên file."""
        settings = self.get_settings()
        if "thickness_keywords" not in settings:
            return [dict(item) for item in DEFAULT_THICKNESS_KEYWORDS]
        raw = settings.get("thickness_keywords", [])
        if not isinstance(raw, list):
            return [dict(item) for item in DEFAULT_THICKNESS_KEYWORDS]
        cleaned = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            kw = str(item.get("keyword", "")).strip()
            try:
                thk = float(str(item.get("thickness", "")).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if kw and 0.5 <= thk <= 100.0:
                cleaned.append({"keyword": kw, "thickness": thk})
        return cleaned

    def get_default_thickness(self):
        """Lấy độ dày mặc định khi tên file không khớp bất kỳ keyword nào (None = tự dò)."""
        val = self.get_settings().get("default_thickness")
        if val is None or str(val).strip() == "":
            return None
        try:
            f = float(str(val).replace(",", "."))
            return f if 0.5 <= f <= 100.0 else None
        except (TypeError, ValueError):
            return None

    def set_default_thickness(self, val):
        """Lưu độ dày mặc định khi không khớp keyword (truyền None/rỗng để tắt)."""
        parsed = None
        if val is not None and str(val).strip() != "":
            f = float(str(val).replace(",", "."))
            if 0.5 <= f <= 100.0:
                parsed = f
        self.update_settings({"default_thickness": parsed})
        return parsed

    def set_thickness_keywords(self, rules):
        """Lưu danh sách quy tắc nhận diện độ dày ván theo từ khóa (chuẩn hóa & loại trùng)."""
        normalized = []
        seen = set()
        for item in rules or []:
            if not isinstance(item, dict):
                continue
            kw = str(item.get("keyword", "")).strip()
            if not kw:
                continue
            try:
                thk = float(str(item.get("thickness", "")).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if not (0.5 <= thk <= 100.0):
                continue
            key_low = kw.lower()
            if key_low in seen:
                continue
            seen.add(key_low)
            normalized.append({"keyword": kw, "thickness": thk})
        self.update_settings({"thickness_keywords": normalized})
        return normalized

