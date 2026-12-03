"""Oracle MQTT cho bộ test Hunonic: ghi lại *lúc nào* thiết bị thật đổi trạng thái.

Test "hẹn giờ chạy đúng giờ" (±10s) hay "ngữ cảnh chạy trong 5s" không kiểm được bằng
ảnh chụp màn hình: cần thời điểm thiết bị báo trạng thái mới. Thiết bị Hunonic báo trạng
thái qua MQTT (topic ``.../ok``), payload mã hoá bằng thư viện native của repo
``hunonicmqtt`` — gọi qua cầu nối ``tools/hunonic_secure`` (xem ``build.sh``).

Luồng giống app HunonicMqtt2026 (``Services/HunonicAPI.swift``, ``MqttManager.swift``):
đăng nhập app-support → lấy danh sách thiết bị của khách → subscribe ``topicsub`` và
``topicpub`` của thiết bị → giải mã → ghi sự kiện với **giờ nhận trên máy này**.

Bí mật (khoá ký API, tài khoản broker) không nằm trong repo này: đọc từ biến môi trường,
nếu thiếu thì đọc từ mã nguồn hunonicmqtt trên máy (``HUNONIC_MQTT_REPO``).

CLI dò định dạng payload::

    .venv/bin/python apps/test_console/hunonic_oracle.py probe --device "Ổ cắm 12" --seconds 60
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import threading
import time
from typing import Any
import urllib.parse
import urllib.request

LOGIN_URL = "https://tools.hunonicpro.com/appSupport/login.php"
API_BASE = "https://api.hunonicpro.com/v3"
ACCESS_KEY_CODE = 58
HERE = Path(__file__).resolve().parent
DEFAULT_HELPER = HERE / "data" / "bin" / "hunonic-secure"


class OracleError(RuntimeError):
    """Oracle không dùng được (thiếu cấu hình, đăng nhập lỗi, không thấy thiết bị...)."""


# ── Cấu hình ─────────────────────────────────────────────────────────────
def _dotenv() -> dict[str, str]:
    """``HUNONIC_*`` trong ``.env`` của repo (tiến trình Test ID không nạp .env)."""
    path = Path(os.getenv("ARTEMIS_DIR") or HERE.parents[1]) / ".env"
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        key, equal, value = line.strip().partition("=")
        if equal and key.startswith("HUNONIC_"):
            values[key.strip()] = value.strip().strip("'\"")
    return values


def _swift_constants() -> dict[str, str]:
    """Hằng số trong mã nguồn hunonicmqtt trên máy (không sao chép vào repo này)."""
    repo = Path(os.getenv("HUNONIC_MQTT_REPO") or Path.home() / "Developer" / "hunonicmqtt")
    found: dict[str, str] = {}
    try:
        api = (repo / "HunonicMqtt2026/Services/HunonicAPI.swift").read_text(encoding="utf-8")
        model = (repo / "HunonicMqtt2026/ViewModels/AppViewModel.swift").read_text(encoding="utf-8")
    except OSError:
        return found
    for name, key in (("secretKey", "secret_key"), ("accessKey", "access_key")):
        match = re.search(rf'static let {name} = "([^"]+)"', api)
        if match:
            found[key] = match.group(1)
    broker = re.search(
        r'MqttInfo\(\s*username:\s*"([^"]*)",\s*password:\s*"([^"]*)",\s*uri:\s*"([^"]*)",\s*tcp:\s*"([^"]*)"',
        model,
    )
    if broker:
        found.update(mqtt_user=broker.group(1), mqtt_password=broker.group(2),
                     mqtt_host=broker.group(3), mqtt_port=broker.group(4))
    return found


@dataclass
class OracleConfig:
    support_account: str
    support_password: str
    customer: str
    secret_key: str
    access_key: str
    mqtt_host: str
    mqtt_port: int
    mqtt_user: str
    mqtt_password: str
    helper: Path = DEFAULT_HELPER

    @classmethod
    def from_env(cls, customer: str = "") -> OracleConfig:
        local = _swift_constants()
        dotenv = _dotenv()

        def value(env: str, fallback: str = "") -> str:
            return (os.getenv(env) or dotenv.get(env) or local.get(fallback, "") or "").strip()

        config = cls(
            support_account=value("HUNONIC_SUPPORT_ACCOUNT"),
            support_password=os.getenv("HUNONIC_SUPPORT_PASSWORD") or dotenv.get("HUNONIC_SUPPORT_PASSWORD", ""),
            customer=(customer or value("HUNONIC_CUSTOMER")).strip(),
            secret_key=value("HUNONIC_API_SECRET_KEY", "secret_key"),
            access_key=value("HUNONIC_API_ACCESS_KEY", "access_key"),
            mqtt_host=value("HUNONIC_MQTT_HOST", "mqtt_host"),
            mqtt_port=int(value("HUNONIC_MQTT_PORT", "mqtt_port") or 1883),
            mqtt_user=value("HUNONIC_MQTT_USER", "mqtt_user"),
            mqtt_password=value("HUNONIC_MQTT_PASSWORD", "mqtt_password"),
            helper=Path(os.getenv("HUNONIC_SECURE_BIN") or DEFAULT_HELPER),
        )
        missing = [name for name, present in (
            ("HUNONIC_SUPPORT_ACCOUNT", config.support_account),
            ("HUNONIC_SUPPORT_PASSWORD", config.support_password),
            ("HUNONIC_CUSTOMER", config.customer),
            ("HUNONIC_API_SECRET_KEY", config.secret_key),
            ("HUNONIC_API_ACCESS_KEY", config.access_key),
            ("HUNONIC_MQTT_HOST", config.mqtt_host),
        ) if not present]
        if missing:
            raise OracleError("Oracle MQTT thiếu cấu hình: " + ", ".join(missing) + " (đặt trong .env).")
        if not config.helper.exists():
            raise OracleError(f"Chưa build bộ giải mã: chạy sh tools/hunonic_secure/build.sh ({config.helper})")
        return config


# ── API app-support ──────────────────────────────────────────────────────
def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def normalize_phone(phone: str) -> str:
    value = phone.strip()
    if value.startswith("+84"):
        value = "0" + value[3:]
    elif value.startswith("84") and len(value) > 9:
        value = "0" + value[2:]
    return "".join(char for char in value if char.isdigit())


def identity(account: str) -> dict[str, str]:
    account = account.strip()
    return {"email": account.lower()} if "@" in account else {"phone": normalize_phone(account)}


def _loose_zero(value: str) -> bool:
    try:
        return float(value.strip()) == 0
    except ValueError:
        return False


def signature(parameters: dict[str, str], access_key: str, secret_key: str) -> str:
    """Bản dịch 1-1 của ``HunonicAPI.signature`` (``hunonicEncodeSign`` của app-support)."""
    make_code = 0
    for key, value in parameters.items():
        if key == "signature":
            continue
        if value and not _loose_zero(value):
            encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
            if re.fullmatch(r"[+-]?\d+", encoded):
                make_code += int(encoded)
            else:
                make_code += ord(encoded[0]) + ord(encoded[len(encoded) // 2]) + ord(encoded[-1])
        else:
            make_code += ord(key[0]) + ACCESS_KEY_CODE
    raw = f"accessKey={access_key}" + md5(str(make_code))
    return md5("sha256fake" + raw + secret_key)


def _multipart(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = "----artemis" + "".join(random.choices("0123456789abcdef", k=16))
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    ) + f"--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _json(request: urllib.request.Request, timeout: float = 20) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise OracleError(f"Gọi API Hunonic lỗi: {exc}") from exc


@dataclass
class CloudDevice:
    id: str
    name: str
    type: str
    root_id: str
    index_in_root: str
    num_device: str
    topicsub: str
    topicpub: str
    home_name: str = ""
    room_name: str = ""
    home_id: str = ""
    root_type: str = ""
    online: bool | None = None
    netkey: str = ""
    appkey: str = ""
    value: str = ""
    device_addr: str = ""  # địa chỉ trong mạng mesh của gateway (gateway_child_info.device_addr)

    @property
    def mode(self) -> str:
        if self.netkey and self.appkey:
            return "mesh"
        return "sim" if "/swsim/" in self.topicsub else "wifi"

    @classmethod
    def from_api(cls, raw: dict, room: dict, home: dict | None = None) -> CloudDevice:
        keys: dict = {}
        for info in (raw.get("gateway_child_info"), raw.get("gateway_info")):
            if isinstance(info, dict) and isinstance(info.get("value"), str):
                try:
                    keys = json.loads(info["value"]) or {}
                except ValueError:
                    keys = {}
                if keys.get("netkey"):
                    break
        text = lambda key: str(raw.get(key) or "")  # noqa: E731
        return cls(
            id=text("id"), name=text("name").strip(), type=text("type"), root_id=text("root_id"),
            index_in_root=text("index_in_root"), num_device=text("num_device"),
            topicsub=text("topicsub"), topicpub=text("topicpub"),
            home_name=str((home or {}).get("name") or room.get("home_name") or ""),
            room_name=str(room.get("name") or ""), home_id=str((home or {}).get("id") or room.get("home_id") or ""),
            root_type=text("root_type"),
            online=None if raw.get("active") is None and raw.get("state") is None else
            str(raw.get("state", raw.get("active"))) in {"1", "true", "True"},
            netkey=str(keys.get("netkey") or ""), appkey=str(keys.get("appkey") or ""), value=text("value"),
            device_addr=str(keys.get("device_addr") if keys.get("device_addr") is not None else ""),
        )


class HunonicCloud:
    def __init__(self, config: OracleConfig):
        self.config = config
        self.token = ""

    def _signed(self, parameters: dict[str, str]) -> dict[str, str]:
        return dict(parameters, signature=signature(parameters, self.config.access_key, self.config.secret_key))

    def login(self) -> str:
        fields = self._signed({**identity(self.config.support_account),
                               "password": md5(self.config.support_password), "app_role": "1"})
        body, content_type = _multipart(fields)
        result = _json(urllib.request.Request(LOGIN_URL, data=body, headers={"Content-Type": content_type}))
        token = ((result.get("data") or {}).get("token_id") or "") if result.get("status") else ""
        if not token:
            raise OracleError(f"Đăng nhập app-support thất bại: {result.get('message') or 'không có token'}")
        self.token = token
        return token

    def _homes(self, home_id: str) -> list[dict]:
        query = self._signed({**identity(self.config.customer), "app_role": "1",
                              "token_id": self.token, "home_id": home_id})
        url = f"{API_BASE}/AppSupport/listDeviceOfHomeSelectForUser?{urllib.parse.urlencode(query)}"
        result = _json(urllib.request.Request(url))
        if result.get("status") is not True:
            raise OracleError(f"Không tải được thiết bị: {result.get('message') or 'status=false'}")
        return list(result.get("data") or [])

    def devices(self) -> list[CloudDevice]:
        if not self.token:
            self.login()
        found: list[CloudDevice] = []
        for home in self._homes(""):
            if not any(room.get("devices") for room in home.get("rooms") or []):
                home = next((h for h in self._homes(str(home.get("id"))) if str(h.get("id")) == str(home.get("id"))), home)
            for room in home.get("rooms") or []:
                found += [CloudDevice.from_api(raw, room, home) for raw in room.get("devices") or []]
        return found

    def find(self, name: str, home: str = "") -> CloudDevice:
        wanted = name.strip().casefold()
        matches = [d for d in self.devices() if d.name.casefold() == wanted
                   and (not home or d.home_name.casefold() == home.strip().casefold())]
        if not matches:
            raise OracleError(f"Tài khoản {self.config.customer} không có thiết bị tên {name!r}.")
        if len({(d.root_id, d.index_in_root) for d in matches}) > 1:
            homes = sorted({d.home_name for d in matches})
            raise OracleError(f"Có nhiều thiết bị tên {name!r} (nhà: {', '.join(homes)}); cần chỉ rõ nhà.")
        return matches[0]


# ── Giải mã ──────────────────────────────────────────────────────────────
class Decryptor:
    """Một tiến trình ``hunonic-secure`` sống suốt phiên ghi."""

    def __init__(self, helper: Path):
        self._process = subprocess.Popen(
            [str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1,
        )
        self._lock = threading.Lock()

    def call(self, request: dict) -> dict:
        with self._lock:
            if self._process.poll() is not None:
                raise OracleError("Bộ giải mã hunonic-secure đã thoát.")
            self._process.stdin.write(json.dumps(request) + "\n")
            self._process.stdin.flush()
            line = self._process.stdout.readline()
        try:
            return json.loads(line)
        except ValueError:
            return {"ok": False, "error": "bad reply"}

    def decrypt(self, device: CloudDevice, payload: bytes) -> str | None:
        b64 = base64.b64encode(payload).decode("ascii")
        try:
            text_payload = payload.decode("utf-8")
        except UnicodeDecodeError:
            text_payload = ""
        attempts = {
            "mesh": {"mode": "mesh", "netkey": device.netkey, "appkey": device.appkey, "b64": b64},
            "wifi": {"mode": "wifi", "key": device.root_id, "b64": b64},
            "sim": {"mode": "sim", "key": device.root_id, "b64": text_payload},
        }
        order = [device.mode] + [mode for mode in attempts if mode != device.mode]
        for mode in order:
            if mode == "mesh" and not device.netkey:
                continue
            reply = self.call({"op": "decrypt", **attempts[mode]})
            if reply.get("ok") and reply.get("text"):
                return reply["text"]
        return None

    def close(self) -> None:
        if self._process.poll() is None:
            self._process.stdin.close()
            self._process.terminate()


# ── Trạng thái ───────────────────────────────────────────────────────────
_ON, _OFF = "bật", "tắt"


_NOT_CONTROL = (False, None)


def _code_state(code: Any, channel: str) -> str | None:
    """Mã hành động chung của app: kênh k bật = 2k-1, tắt = 2k (SwitchCmdNew.getCodeActionTurn,
    LanCmd.cmdControl, IoGatewayModuleCmd); 0 = giữ nguyên."""
    if not isinstance(code, int) or code < 1 or str((code + 1) // 2) != (channel or "1"):
        return None
    return _ON if code % 2 else _OFF


def control_state(data: dict, device: CloudDevice) -> tuple[bool, str | None]:
    """(nhận ra định dạng lệnh điều khiển?, trạng thái của *đúng* thiết bị này hoặc None).

    Định dạng lấy bằng cách chạy chính hàm bật/tắt của app cho mọi root_type
    (tools/hunonic_sim/profiles.js → kb/hunonic-device-profiles.json):
      MQTT  {"<root>":0,"action":mã}                    công tắc wifi, bộ đa năng, LED…
            {"<root>":0,"actions":[mã kênh1, mã kênh2…]} công tắc SIM (swsimv2/v3)
            {"<root>":1,"actions":[mã…]}                 bộ đa năng nhiều đầu ra (hẹn giờ/ngữ cảnh)
            {"<root>":15,"output":[mã…]}                 bộ đa năng báo trạng thái mọi đầu ra
      LAN   {"gateway":50,"device_addr":A,"action":mã}   công tắc mesh
            {"gateway":50,"device_addr":A,"actions":[trạng thái kênh 1, kênh 2…]}  bộ trung tâm báo trạng thái
            {"gateway":998|1002,"dev":[{"addr":A,"acts":[mã]}]}  mesh đời mới / gộp lệnh
            {"gateway":610|617,"addr":A,"action":1|2}    DALI master / SwDled bật tắt cả mạng
            {"gateway":612,"device_addr":A,"group_ids":[…]} nhóm DALI (index_in_root-2)
    Phản hồi có "result": 0 (thiết bị từ chối) không tính.
    """
    if str(data.get("result", 1)) == "0":
        return True, None
    root = getattr(device, "root_type", "")
    channel = str(device.index_in_root or "1")
    addr = str(getattr(device, "device_addr", "") or "")
    head = data.get(root) if root else None
    if head is not None:
        head = str(head)
        if head == "0" and "action" in data:
            return True, _code_state(data["action"], channel)
        if head == "0" and isinstance(data.get("actions"), list):  # SIM: vị trí cặp kênh
            codes = data["actions"]
            index = int(channel) - 1 if channel.isdigit() else 0
            return True, _code_state(codes[index], channel) if 0 <= index < len(codes) else None
        if head in {"1", "15"}:
            codes = data.get("actions") if head == "1" else data.get("output")
            if isinstance(codes, list):
                mine = [c for c in codes if _code_state(c, channel)]
                return True, _code_state(mine[0], channel) if mine else None
        return _NOT_CONTROL
    gateway = str(data.get("gateway", ""))
    if not gateway:
        return _NOT_CONTROL
    if gateway == "50" and "action" in data:
        return True, _code_state(data["action"], channel) if str(data.get("device_addr")) == addr else None
    if gateway == "50" and isinstance(data.get("actions"), list):
        # Bộ trung tâm báo trạng thái mọi kênh của công tắc mesh (EspHandler.setSwitchTurnStatus):
        # actions[kênh-1] lẻ = bật, chẵn (kể cả 0) = tắt. Bắt được khi bấm nút NEO thật
        # (03/12/2026): {"gateway":50,"u":0,"device_addr":57,"act_id":33,"actions":[1,0]}.
        if str(data.get("device_addr")) != addr or not channel.isdigit():
            return True, None
        states, index = data["actions"], int(channel) - 1
        value = states[index] if 0 <= index < len(states) else None
        return True, (_ON if value % 2 else _OFF) if isinstance(value, int) else None
    if gateway in {"998", "1002"} and isinstance(data.get("dev"), list):
        for item in data["dev"]:
            if isinstance(item, dict) and str(item.get("addr")) == addr:
                for code in item.get("acts") or []:
                    if (state := _code_state(code, channel)):
                        return True, state
        return True, None
    if gateway in {"610", "617"} and "action" in data:
        if str(data.get("addr")) != addr:
            return True, None
        return True, {1: _ON, 2: _OFF}.get(data["action"])
    if gateway == "612" and isinstance(data.get("group_ids"), list):
        if str(data.get("device_addr")) != addr or not channel.isdigit():
            return True, None
        groups, index = data["group_ids"], int(channel) - 2
        return True, {1: _ON, 2: _OFF}.get(groups[index]) if 0 <= index < len(groups) else None
    return _NOT_CONTROL


def payload_state(data: Any, device: CloudDevice) -> str | None:
    """``bật`` / ``tắt`` của đúng kênh thiết bị trong một payload đã giải mã, hoặc None.

    Định dạng xác nhận được từ REST: ``{"turn": 1}`` = bật, ``{"turn": 2}`` = tắt (giống
    ``value`` của danh sách thiết bị). Kênh của công tắc nhiều nút: payload phải nêu chỉ số
    trùng ``index_in_root``; payload không nêu kênh chỉ được tính cho thiết bị một kênh.
    Cần xác nhận lại bằng ``probe`` trên thiết bị thật trước khi tin số đo.
    """
    if isinstance(data, list):
        states = {payload_state(item, device) for item in data} - {None}
        return states.pop() if len(states) == 1 else None
    if not isinstance(data, dict):
        return None
    multi = (device.num_device or "1") not in {"", "0", "1"}
    channel = next((str(data[key]) for key in ("index", "index_in_root", "channel", "button", "id_index")
                    if key in data), None)
    if channel is not None and channel != str(device.index_in_root):
        return None
    if channel is None:
        known, state = control_state(data, device)
        if known:
            return state
    if channel is None and multi:
        nested = data.get(str(device.index_in_root))
        return _turn(nested) if nested is not None else None
    for key in ("turn", "value", "state", "action"):
        if key in data:
            return _turn(data[key])
    return None


def _turn(value: Any) -> str | None:
    if isinstance(value, dict):
        return _turn(value.get("turn"))
    text = str(value).strip().casefold()
    if text in {"1", "on", "true", "bật"}:
        return _ON
    if text in {"2", "0", "off", "false", "tắt"}:
        return _OFF
    return None


@dataclass
class Event:
    t: float
    topic: str
    direction: str  # "report" (topic .../ok) | "command"
    text: str
    state: str | None

    def as_dict(self) -> dict:
        return {"t": round(self.t, 3), "topic": self.topic, "direction": self.direction,
                "text": self.text, "state": self.state}


@dataclass
class Recorder:
    """Ghi mọi tin MQTT của một (hoặc vài) thiết bị, kèm giờ nhận ``time.time()``."""

    config: OracleConfig
    devices: list[CloudDevice]
    log_path: Path | None = None
    events: dict[str, list[Event]] = field(default_factory=dict)
    gaps: list[tuple[float, float]] = field(default_factory=list)

    def start(self, timeout: float = 15) -> Recorder:
        import paho.mqtt.client as mqtt

        self._decryptor = Decryptor(self.config.helper)
        self._connected = threading.Event()
        self._lock = threading.Lock()
        self._down_since: float | None = None
        self._topics: dict[str, list[CloudDevice]] = {}
        for device in self.devices:
            self.events.setdefault(device.id, [])
            for topic in {device.topicsub, device.topicpub} - {""}:
                self._topics.setdefault(topic, []).append(device)
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id=f"ArtemisOracle_{random.randint(100000, 999999)}", clean_session=True)
        if self.config.mqtt_user:
            client.username_pw_set(self.config.mqtt_user, self.config.mqtt_password)
        client.reconnect_delay_set(1, 5)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        client.connect_async(self.config.mqtt_host, self.config.mqtt_port, keepalive=60)
        client.loop_start()
        if not self._connected.wait(timeout):
            self.stop()
            raise OracleError(f"Không kết nối được MQTT {self.config.mqtt_host}:{self.config.mqtt_port}.")
        return self

    def _on_connect(self, client, userdata, flags, reason, properties=None):
        if getattr(reason, "is_failure", False):
            return
        for topic in self._topics:
            client.subscribe(topic, qos=1)
        if self._down_since is not None:
            self.gaps.append((self._down_since, time.time()))
            self._down_since = None
        self._connected.set()

    def _on_disconnect(self, client, userdata, flags, reason, properties=None):
        self._down_since = time.time()

    def _on_message(self, client, userdata, message):
        received = time.time()
        direction = "report" if message.topic.endswith("/ok") else "command"
        for device in self._topics.get(message.topic, []):
            text = self._decryptor.decrypt(device, message.payload) or ""
            try:
                data = json.loads(text) if text else None
            except ValueError:
                data = None
            event = Event(received, message.topic, direction, text, payload_state(data, device))
            with self._lock:
                self.events[device.id].append(event)
            if self.log_path:
                with self.log_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"device": device.name, **event.as_dict()}, ensure_ascii=False) + "\n")

    def snapshot(self, device: CloudDevice) -> list[Event]:
        with self._lock:
            return list(self.events.get(device.id, []))

    def first_state(self, device: CloudDevice, state: str, since: float, direction: str = "report") -> Event | None:
        return next((event for event in self.snapshot(device)
                     if event.t >= since and event.state == state and event.direction == direction), None)

    def wait_state(self, device: CloudDevice, state: str, since: float, until: float) -> Event | None:
        while time.time() < until:
            event = self.first_state(device, state, since)
            if event:
                return event
            time.sleep(0.2)
        return self.first_state(device, state, since)

    def offline_during(self, start: float, end: float) -> bool:
        gaps = list(self.gaps) + ([(self._down_since, time.time())] if self._down_since else [])
        return any(a < end and b > start for a, b in gaps)

    def stop(self) -> None:
        client = getattr(self, "_client", None)
        if client is not None:
            client.loop_stop()
            client.disconnect()
        decryptor = getattr(self, "_decryptor", None)
        if decryptor is not None:
            decryptor.close()


# ── Đồng hồ điện thoại ───────────────────────────────────────────────────
def phone_clock_offset(run) -> float:
    """Giây điện thoại đi trước máy này (đo 3 lần, lấy lần có độ trễ adb nhỏ nhất)."""
    samples = []
    for _ in range(3):
        before = time.time()
        output = run("shell", "date", "+%s.%N").strip()
        after = time.time()
        try:
            samples.append((after - before, float(output) - (before + after) / 2))
        except ValueError:
            continue
    if not samples:
        raise OracleError("Không đọc được giờ điện thoại.")
    return min(samples)[1]


# ── Giả lập bản tin (chỉ nhà test được phép) ─────────────────────────────
class FakeNotAllowed(OracleError):
    pass


def fake_allowed(customer: str, home: str) -> bool:
    """``HUNONIC_FAKE_MQTT_ALLOW`` (env hoặc .env): "0999:Mesh 1,0972842548:Dled" — chỉ các cặp
    tài khoản:nhà này mới được gửi bản tin giả lên broker thật. Không đặt = không cho gửi."""
    raw = os.getenv("HUNONIC_FAKE_MQTT_ALLOW") or _dotenv().get("HUNONIC_FAKE_MQTT_ALLOW", "")
    pairs = {tuple(part.strip().casefold() for part in item.split(":", 1))
             for item in raw.split(",") if ":" in item}
    return (normalize_phone(customer) if "@" not in customer else customer.casefold(), home.strip().casefold()) in {
        (normalize_phone(a) if "@" not in a else a, b) for a, b in pairs}


def fake_publish(config: OracleConfig, device: CloudDevice, topic: str, payload: dict | str,
                 log=print, timeout: float = 10) -> str:
    """Mã hoá ``payload`` theo kênh của ``device`` (mesh: netkey/appkey của mạng) rồi publish lên
    ``topic``. Trả về base64 đã gửi. Mọi lần gửi đều in ra dòng "GIẢ LẬP MQTT"."""
    if not fake_allowed(config.customer, device.home_name):
        raise FakeNotAllowed(f"Không được gửi bản tin giả tới {config.customer} / {device.home_name}: "
                             "thêm cặp tài khoản:nhà vào HUNONIC_FAKE_MQTT_ALLOW nếu đây là nhà test.")
    if not topic.startswith("u/") or any(c in topic for c in "#+"):
        raise OracleError(f"Topic không hợp lệ cho bản tin giả: {topic}")
    text = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
    decryptor = Decryptor(config.helper)
    try:
        request = ({"op": "encrypt", "mode": "mesh", "netkey": device.netkey, "appkey": device.appkey, "text": text}
                   if device.mode == "mesh" else {"op": "encrypt", "mode": device.mode, "key": device.root_id, "text": text})
        reply = decryptor.call(request)
        if not reply.get("ok"):
            raise OracleError(f"Không mã hoá được bản tin giả: {reply.get('error')}")
        b64 = reply["b64"]
        check = decryptor.decrypt(device, base64.b64decode(b64))
        if (check or "").strip() != text:
            raise OracleError("Mã hoá xong giải mã lại không khớp: dừng, không gửi.")
    finally:
        decryptor.close()
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"artemis-fake-{int(time.time())}")
    if config.mqtt_user:
        client.username_pw_set(config.mqtt_user, config.mqtt_password)
    client.connect(config.mqtt_host, config.mqtt_port, keepalive=30)
    client.loop_start()
    try:
        info = client.publish(topic, base64.b64decode(b64), qos=1)
        info.wait_for_publish(timeout)
        if not info.is_published():
            raise OracleError(f"Broker không xác nhận bản tin giả trên {topic}.")
    finally:
        client.loop_stop()
        client.disconnect()
    log(f"GIẢ LẬP MQTT → {topic}: {text}")
    return b64


# ── CLI dò định dạng ─────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="Oracle MQTT Hunonic")
    sub = parser.add_subparsers(dest="command", required=True)
    probe = sub.add_parser("probe", help="In mọi tin MQTT đã giải mã của một thiết bị")
    probe.add_argument("--device", required=True)
    probe.add_argument("--home", default="")
    probe.add_argument("--customer", default="")
    probe.add_argument("--seconds", type=float, default=60)
    devices = sub.add_parser("devices", help="Liệt kê thiết bị của khách hàng")
    devices.add_argument("--customer", default="")
    args = parser.parse_args()

    config = OracleConfig.from_env(args.customer)
    cloud = HunonicCloud(config)
    if args.command == "devices":
        for device in cloud.devices():
            print(f"{device.home_name} / {device.room_name} / {device.name} · type={device.type} "
                  f"kênh={device.index_in_root}/{device.num_device} mã={device.mode} value={device.value}")
        return
    device = cloud.find(args.device, args.home)
    print(f"Thiết bị {device.name}: type={device.type} kênh={device.index_in_root}/{device.num_device} "
          f"mã={device.mode}\n  sub={device.topicsub}\n  pub={device.topicpub}\n  REST value={device.value}")
    recorder = Recorder(config, [device]).start()
    print(f"Đang nghe {args.seconds:.0f}s — bật/tắt thiết bị trên app để xem payload.")
    seen = 0
    deadline = time.time() + args.seconds
    try:
        while time.time() < deadline:
            events = recorder.snapshot(device)
            for event in events[seen:]:
                stamp = time.strftime("%H:%M:%S", time.localtime(event.t)) + f".{int(event.t % 1 * 1000):03d}"
                print(f"{stamp} {event.direction:7s} state={event.state or '?':4s} {event.text or '(không giải mã được)'}")
            seen = len(events)
            time.sleep(0.2)
    finally:
        recorder.stop()


if __name__ == "__main__":
    main()
