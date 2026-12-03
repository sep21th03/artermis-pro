"""Deterministic Hunonic regression flow, launched by the Artemis console."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET


PACKAGE = "com.iot.hunonic"

TAB_WORKFLOWS = {
    "navigation.open_home": "home-tab",
    "navigation.open_rooms": "rooms-tab",
    "navigation.open_collections": "scenes-tab",
    "navigation.open_menu": "home-menu-tab",
}

MENU_WORKFLOWS = {
    "navigation.open_house_management": ("menu-manage-houses", "house-management-header"),
    "navigation.open_device_share_manager": ("menu-manage-shared-devices", "shared-devices-header"),
    "navigation.open_notifications": ("menu-notifications", "notifications-header"),
    "notification.view_center": ("menu-notifications", "notifications-header"),
    "device.manage_shares": ("menu-manage-shared-devices", "shared-devices-header"),
}

DIRECT_WORKFLOWS = {
    "device.view_all": ("rooms-tab", "rooms-all-devices", None),
    "navigation.open_all_devices": ("rooms-tab", "rooms-all-devices", None),
    # Starts from the device-detail precondition stated by the KB workflow.
    "navigation.open_device_timers": (None, "device-timers", "alarm-add"),
}

WORKFLOW_PATTERNS = {
    "home.switch_house": r"đăng nhập tài khoản\s+(\S+)\s+chuyển sang nhà\s+(.+)",
    "device.toggle_power": r"(bật|tắt)\s+(?:công tắc\s+|thiết bị\s+)?(.+)",
}


def _ascii_scene_name(target, action):
    value = unicodedata.normalize("NFKD", f"Test {target} {action}")
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^A-Za-z0-9 _-]+", " ", value)
    value = " ".join(value.split()).strip()[:35]
    return f"{value} {time.strftime('%H%M')}"[:40]


def _scene_press_arguments(goal):
    """Extract slots after KB has selected scene.create_press.

    This intentionally does not prescribe a sentence template.  The tester can
    place the action and device anywhere in the request; only the workflow's
    required fields (target device and on/off state) are extracted.
    """
    action_matches = re.findall(r"(?<!\w)(bật|tắt)(?!\w)", goal, re.IGNORECASE)
    device_match = re.search(
        r"(?P<target>(?:công\s*tắc|thiết\s*bị)\s+.+?)(?=\s+(?:bật|tắt)(?:\W|$)|[;,\n.]|$)",
        goal, re.IGNORECASE,
    )
    if not action_matches or not device_match:
        raise RuntimeError("KB nhận ra tạo ngữ cảnh, nhưng còn thiếu tên thiết bị hoặc trạng thái bật/tắt.")
    target = " ".join(device_match.group("target").split()).strip()
    action = action_matches[-1].casefold()
    explicit_name = re.search(r"(?:tên|tên là|đặt tên)\s*[:=]?\s*[\"']([^\"']+)[\"']", goal, re.IGNORECASE)
    name = explicit_name.group(1).strip() if explicit_name else _ascii_scene_name(target, action)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}", name):
        raise RuntimeError("Tên ngữ cảnh cần tối đa 40 ký tự ASCII.")
    return name, action, target


def recipes():
    """Module recipe — nạp được cả khi chạy script lẫn khi import theo package."""
    try:
        import testid_recipe
    except ImportError:
        from apps.test_console import testid_recipe
    return testid_recipe


#: Kịch bản kiểm tra theo thời gian (``hunonic_scenarios``), không phải workflow KB.
SCENARIO_WORKFLOWS = {"timer.verify_fire", "scene.verify_press", "scene.verify_automation"}
_STATE = r"(bật|tắt)"
_QUOTED = r"[\"“']?(.+?)[\"”']?"


def resolve_scenario(goal):
    """Câu kiểm tra theo thời gian -> (kịch bản, đối số), hoặc None.

    - ``kiểm tra hẹn giờ bật Ổ cắm 12 [lưu server|thiết bị] [chạy đúng giờ]``
    - ``kiểm tra ngữ cảnh "Tên" bật Công tắc 8``
    - ``kiểm tra tự động khi Công tắc 10 bật thì bật Ổ cắm 12``
    """
    text = " ".join(goal.strip().split())
    lead = r"(?:kiểm tra|test)\s+"
    if match := re.fullmatch(
        lead + r"hẹn giờ\s+" + _STATE + r"\s+(.+?)(?:\s+lưu\s+(?:trên\s+|dưới\s+|lên\s+)?(server|thiết bị))?"
        r"(?:\s+(?:có\s+)?chạy đúng giờ(?:\s+không)?)?",
        text, re.IGNORECASE,
    ):
        action, name, storage = match.groups()
        return "timer.verify_fire", (action.casefold(), name.strip(" \"“”'"), (storage or "").casefold())
    if match := re.fullmatch(
        lead + r"(?:ngữ cảnh\s+)?tự động\s+khi\s+" + _QUOTED + r"\s+" + _STATE
        + r"\s+thì\s+" + _STATE + r"\s+" + _QUOTED,
        text, re.IGNORECASE,
    ):
        trigger, trigger_state, action, target = match.groups()
        return "scene.verify_automation", (trigger, trigger_state.casefold(), target, action.casefold())
    if match := re.fullmatch(
        lead + r"ngữ cảnh\s+(?:chạy khi ấn\s+)?" + _QUOTED + r"\s+" + _STATE + r"\s+" + _QUOTED,
        text, re.IGNORECASE,
    ):
        scene, action, target = match.groups()
        return "scene.verify_press", (scene, action.casefold(), target)
    return None


def run_scenario(device, workflow, arguments):
    try:
        import hunonic_scenarios as scenarios
    except ImportError:
        from apps.test_console import hunonic_scenarios as scenarios
    flows = sys.modules[__name__]
    if workflow == "timer.verify_fire":
        action, name, storage = arguments
        names = [name]
    elif workflow == "scene.verify_press":
        scene, action, name = arguments
        names = [name]
    else:
        trigger, trigger_state, name, action = arguments
        names = [trigger, name]
    oracle = scenarios.start_oracle(names)
    try:
        if workflow == "timer.verify_fire":
            scenarios.verify_timer_fire(flows, device, action, name, storage, oracle)
        elif workflow == "scene.verify_press":
            scenarios.verify_scene_press(flows, device, scene, action, name, oracle)
        else:
            scenarios.verify_scene_automation(flows, device, trigger, trigger_state, name, action, oracle)
    finally:
        if oracle is not None:
            oracle.stop()


def resolve_goal(goal, workflow_hint=""):
    workflow = goal.strip().casefold()
    # Recipe đã duyệt thắng flow Python: workflow id gõ trực tiếp (có thể kèm
    # "; tên=giá trị") hoặc workflow KB đã chọn qua kênh lexical.
    store = recipes()
    head = goal.strip().partition(";")[0].strip().casefold()
    for candidate in dict.fromkeys((head, workflow_hint)):
        recipe = store.verified_recipe(candidate) if candidate else None
        if recipe:
            return candidate, store.slot_arguments(store.extract_slots(recipe, goal))
    scenario = resolve_scenario(goal)
    if scenario:
        return scenario
    if workflow in TAB_WORKFLOWS or workflow in MENU_WORKFLOWS or workflow in DIRECT_WORKFLOWS:
        return workflow, ()
    if workflow_hint in TAB_WORKFLOWS or workflow_hint in MENU_WORKFLOWS or workflow_hint in DIRECT_WORKFLOWS:
        return workflow_hint, ()
    if workflow_hint == "scene.create_press":
        return workflow_hint, _scene_press_arguments(goal)
    if workflow.startswith("tạo ngữ cảnh chạy khi ấn"):
        match = re.fullmatch(
            r"tạo ngữ cảnh chạy khi ấn\s+([^;]+);\s*hành động=(bật|tắt)\s+([^;]+)",
            goal.strip(), re.IGNORECASE,
        )
        if not match:
            raise RuntimeError("Dùng: tạo ngữ cảnh chạy khi ấn <tên>; hành động=bật <tên thiết bị>.")
        name, action, target = (part.strip() for part in match.groups())
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}", name):
            raise RuntimeError("Tên ngữ cảnh Test ID hiện hỗ trợ tối đa 40 ký tự ASCII.")
        return "scene.create_press", (name, action.casefold(), target)
    if match := re.fullmatch(
        r"bật\s*(?:[/–-]\s*|rồi\s+|và\s+|\s+)tắt\s+(.+?)\s+(\d+)\s+lần",
        goal.strip(), re.IGNORECASE,
    ):
        name, count = match.groups()
        if len(count) > 2 or not 1 <= int(count) <= 10:
            raise RuntimeError("Số chu kỳ bật rồi tắt phải từ 1 đến 10.")
        return "device.toggle_power", ("chu kỳ", name, count)
    if match := re.fullmatch(
        r"vào màn chi tiết của thiết bị\s+(.+?)\s+tạo\s+(?:(?:1|một)\s+)?hẹn giờ"
        r"(?:\s+lưu\s+(?:trên\s+)?(server|thiết bị))?"
        r"(?:\s+(?:hành động\s+)?(bật|tắt)(?: công tắc)?)?",
        goal.strip(), re.IGNORECASE,
    ):
        name, storage, action = match.groups()
        return "timer.create_device_timer", (name, "", "", (action or "").casefold(), (storage or "").casefold())
    if match := re.fullmatch(r"(tạo|sửa|xóa|xoá)\s+hẹn giờ\s+(?:cho\s+)?(.+)", goal.strip(), re.IGNORECASE):
        operation, fields = match.groups()
        workflow = {
            "tạo": "timer.create_device_timer", "sửa": "timer.edit_device_timer",
            "xóa": "timer.delete_device_timer", "xoá": "timer.delete_device_timer",
        }[operation.casefold()]
        return workflow, parse_timer_fields(workflow, fields)
    for workflow, pattern in WORKFLOW_PATTERNS.items():
        if match := re.fullmatch(pattern, goal.strip(), re.IGNORECASE):
            return workflow, tuple(value.strip() for value in match.groups())
    # Device-action KB entries are source rules used inside a scene editor.
    # An explicit workflow id avoids guessing a device family from its name.
    head, separator, tail = goal.strip().partition(";")
    workflow = head.casefold()
    if separator and workflow in DEVICE_ACTION_WORKFLOWS:
        values = {}
        for field in tail.split(";"):
            key, equal, value = field.partition("=")
            key, value = key.strip().casefold(), value.strip()
            if not equal or key not in {"thiết bị", "lua chon", "lựa chọn"} or not value:
                raise RuntimeError(
                    "Dùng: <device_action.workflow>; thiết bị=<tên>; lựa chọn=<số option>."
                )
            values["lựa chọn" if key in {"lua chon", "lựa chọn"} else key] = value
        if set(values) != {"thiết bị", "lựa chọn"} or not values["lựa chọn"].isdecimal():
            raise RuntimeError("Cần tên thiết bị và số lựa chọn từ 0.")
        option = int(values["lựa chọn"])
        if option > 20:
            raise RuntimeError("Số lựa chọn không hợp lệ.")
        return workflow, (values["thiết bị"], str(option))
    raise RuntimeError("KB chưa có bộ thực thi Test ID cho yêu cầu này.")


TIMER_WORKFLOWS = {
    "timer.create_device_timer",
    "timer.edit_device_timer",
    "timer.delete_device_timer",
}

DEVICE_ACTION_WORKFLOWS = {
    "device_action.selector", "device_action.switch", "device_action.sdoor",
    "device_action.bottomsheet.sdoor", "device_action.neo_r6", "device_action.bottomsheet.neo_r6",
    "device_action.gate", "device_action.gate_hun", "device_action.blind", "device_action.fan",
    "device_action.smart_lock", "device_action.ocs_wifi", "device_action.rf_remote",
    "device_action.rf_button_collection", "device_action.rf_event", "device_action.ir_rf_child",
    "device_action.buoy_thief_shock", "device_action.doorbell_hsrf", "device_action.camera",
    "device_action.driver_led_dali", "device_action.io_gateway", "device_action.led_ht",
    "device_action.stair_led", "device_action.meter_atm", "device_action.motion_rada_sensor",
    "device_action.ths_sensor",
}


def parse_timer_fields(workflow, text):
    name, *fields = (segment.strip() for segment in text.split(";"))
    if not name:
        raise RuntimeError("Cần tên chính xác của thiết bị.")
    values = {}
    for field in fields:
        key, separator, value = field.partition("=")
        key, value = key.strip().casefold(), value.strip().casefold()
        if not separator or key not in {"lịch", "giờ", "hành động", "nơi lưu"} or not value or key in values:
            raise RuntimeError("Dùng tên thiết bị; lịch=HH:mm; giờ=HH:mm; hành động=bật/tắt; nơi lưu=server/thiết bị.")
        values[key] = value
    for key in ("lịch", "giờ"):
        if key in values and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", values[key]):
            raise RuntimeError(f"Trường {key} phải có dạng HH:mm.")
    if values.get("hành động", "") not in {"", "bật", "tắt"} or values.get("nơi lưu", "") not in {"", "server", "thiết bị"}:
        raise RuntimeError("Hành động là bật/tắt. Nơi lưu là server/thiết bị.")
    if ("lịch" in values) != (workflow != "timer.create_device_timer"):
        raise RuntimeError("Sửa hoặc xóa cần lịch=HH:mm để chọn lịch hiện có.")
    changes = set(values) - {"lịch"}
    if workflow == "timer.delete_device_timer" and changes:
        raise RuntimeError("Xóa lịch chỉ nhận tên thiết bị và lịch=HH:mm.")
    if workflow == "timer.edit_device_timer" and not changes:
        raise RuntimeError("Cần ít nhất một trường để sửa.")
    return name, *(values.get(key, "") for key in ("lịch", "giờ", "hành động", "nơi lưu"))


def app_in_foreground(device):
    # "dumpsys window windows" in rỗng trên Android 14 (SM-A066B); "dumpsys window" có mCurrentFocus.
    focus = device.run("shell", "dumpsys", "window")
    line = next((l for l in focus.splitlines() if "mCurrentFocus" in l or "mFocusedApp" in l), "")
    return PACKAGE in line or not line  # không đọc được thì coi như đang mở, giữ hành vi cũ


def select_tab(device, test_id):
    match = identified(test_id)
    node = None
    for _ in range(4):
        try:
            node = device.wait("tab được yêu cầu", match, timeout=3)
            break
        except RuntimeError:
            if not app_in_foreground(device):
                # App đã thoát (về launcher) hoặc bị app khác che: mở lại, Back không giúp được.
                device.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
                time.sleep(3)
                continue
            # Đang ở màn con (chi tiết phòng/thiết bị, form...) không có thanh tab: lùi lại.
            device.run("shell", "input", "keyevent", "4")
            time.sleep(0.8)
    if node is None:
        node = device.wait("tab được yêu cầu", match)
    if node.get("selected") != "true":
        if node.get("enabled") != "true" or node.get("clickable") != "true":
            raise RuntimeError("Tab hiện không thao tác được.")
        device.tap(node)
        device.wait("tab được chọn", lambda candidate: match(candidate) and candidate.get("selected") == "true")


def open_tab(device, test_id):
    select_tab(device, test_id)
    print(f"PASS: đã xác minh tab {test_id} được chọn.")


def open_menu_screen(device, menu_id, header_id):
    header = identified(header_id)
    if not any(map(header, device.nodes())):
        select_tab(device, "home-menu-tab")
        item = device.scroll_to("mục cần mở trong Menu", identified(menu_id))
        if item.get("enabled") != "true" or item.get("clickable") != "true":
            raise RuntimeError("Mục Menu hiện không thao tác được.")
        device.tap(item)
        device.wait("tiêu đề màn hình đích", header)
    print(f"PASS: đã xác minh màn hình {header_id}.")


def open_direct_screen(device, tab_id, trigger_id, destination_id):
    if tab_id:
        select_tab(device, tab_id)
    trigger = device.scroll_to("điểm mở màn hình", identified(trigger_id))
    if trigger.get("enabled") != "true" or trigger.get("clickable") != "true":
        raise RuntimeError("Điểm mở màn hình hiện không thao tác được.")
    device.tap(trigger)
    if destination_id:
        device.wait("màn hình đích", identified(destination_id))
    print(f"PASS: đã mở và xác minh {destination_id or trigger_id}.")


#: Khoảng cách tối thiểu giữa hai lần đọc cây UI qua helper, và thời gian chờ UI ổn định sau
#: một thao tác. ``uiautomator dump`` tự chậm ~3s; helper chỉ ~25ms nên phải tự giãn nhịp,
#: nếu không mọi vòng "đọc lại 4 lần" kết thúc trước khi màn hình kịp đổi.
POLL_INTERVAL_S = float(os.getenv("ARTEMIS_UI_POLL_S", "0.8"))
SETTLE_AFTER_INPUT_S = float(os.getenv("ARTEMIS_UI_SETTLE_S", "0.6"))
LOGIN_TIMEOUT_S = float(os.getenv("ARTEMIS_LOGIN_TIMEOUT_S", "60"))


class Device:
    def __init__(self, adb, serial):
        self.serial = serial
        self.command = [adb, "-s", serial]
        self._helper = None
        self._helper_failed = os.getenv("ARTEMIS_UI_SOURCE", "auto").strip().lower() == "uiautomator"
        self._last_input = 0.0
        self._last_dump = 0.0
        directory = os.getenv("ARTEMIS_FIXED_STEPS_DIR")
        self.steps_dir = Path(directory) if directory else None
        self.step_number = 0
        if self.steps_dir:
            self.steps_dir.mkdir(parents=True, exist_ok=True)

    def run(self, *args):
        if args[:2] == ("shell", "input"):
            self._last_input = time.monotonic()
            if self.steps_dir:
                try:
                    return self.record_input(args)
                finally:
                    self._last_input = time.monotonic()
        try:
            return subprocess.check_output(self.command + list(args), timeout=12, text=True)
        finally:
            if args[:2] == ("shell", "input"):
                self._last_input = time.monotonic()

    def record_input(self, args):
        self.step_number += 1
        number = self.step_number
        labels = {"tap": "Chạm", "swipe": "Vuốt hoặc nhấn giữ", "text": "Nhập dữ liệu", "keyevent": "Phím Android"}

        def capture(phase):
            name = f"{number}-{phase}.png"
            try:
                data = subprocess.check_output(self.command + ["exec-out", "screencap", "-p"], timeout=4)
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    (self.steps_dir / name).write_bytes(data)
                    return name
            except (subprocess.SubprocessError, OSError):
                pass
            return ""

        before = capture("before")
        result = "success"
        try:
            return subprocess.check_output(self.command + list(args), timeout=12, text=True)
        except (subprocess.SubprocessError, OSError):
            result = "failed"
            raise
        finally:
            time.sleep(0.25)
            after = capture("after")
            step = {"number": number, "action": args[2], "label": labels.get(args[2], args[2]),
                    "before": before, "after": after, "result": result, "tokens": 0}
            try:
                with (self.steps_dir / "steps.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(step, ensure_ascii=False) + "\n")
            except OSError:
                print("Không lưu được ảnh bước Test ID.", file=sys.stderr)

    def app_version(self):
        if not hasattr(self, "_version"):
            try:
                output = self.run("shell", "dumpsys", "package", PACKAGE)
                match = re.search(r"versionName=(\S+)", output)
                self._version = match.group(1) if match else ""
            except (subprocess.SubprocessError, OSError):
                self._version = ""
        return self._version

    def annotator(self):
        """Gắn testID ảo (bảng định vị sinh từ source) cho APK build không có testID."""
        if not hasattr(self, "_annotator"):
            self._annotator = None
            try:
                import virtual_ids
            except ImportError:
                from apps.test_console import virtual_ids
            if virtual_ids.mode() != "native":
                locators, label = virtual_ids.load(self.app_version())
                if locators:
                    self._annotator = virtual_ids.Annotator(locators, PACKAGE)
                    # Đã biết APK này có testID thật (lần chạy trước thấy) thì không đoán bằng chữ.
                    self._annotator.native_apk = virtual_ids.apk_has_testids(self.serial, self.app_version())
                    print(f"Bảng định vị testID ảo: {label} · chế độ {virtual_ids.mode()}"
                          + (" · APK có testID thật" if self._annotator.native_apk else ""), flush=True)
        return self._annotator

    def _helper_xml(self):
        """Cây UI qua accessibility helper của ARTEMIS (~25ms), hoặc None để dùng uiautomator."""
        if self._helper_failed:
            return None
        try:
            if self._helper is None:
                from artemis.clients.accessibility_client import AccessibilityClient

                client = AccessibilityClient(self.serial, provision_on_connect=False)
                client.connect()
                self._helper = client
                print("Nguồn cây UI: accessibility helper", flush=True)
            return self._helper.get_hierarchy()
        except Exception as error:  # noqa: BLE001 - helper chưa cài/chưa bật: dùng uiautomator
            self._helper_failed = True
            print(f"Nguồn cây UI: uiautomator dump (helper không dùng được: {str(error)[:120]})", flush=True)
            return None

    def _pace(self):
        now = time.monotonic()
        wait = max(SETTLE_AFTER_INPUT_S - (now - self._last_input), POLL_INTERVAL_S - (now - self._last_dump))
        if wait > 0:
            time.sleep(wait)

    def tree(self):
        path = "/data/local/tmp/artemis-fixed-ui.xml"
        for attempt in range(3):
            try:
                xml = None
                if not self._helper_failed:
                    self._pace()
                    xml = self._helper_xml()
                    self._last_dump = time.monotonic()
                if xml is None:
                    self.run("shell", "uiautomator", "dump", path)
                    xml = self.run("exec-out", "cat", path)
                root = ET.fromstring(xml)
                annotator = self.annotator()
                if annotator is not None:
                    known = getattr(annotator, "native_apk", False)
                    annotator.apply(root)
                    if annotator.native_apk and not known:
                        try:
                            import virtual_ids
                        except ImportError:
                            from apps.test_console import virtual_ids
                        virtual_ids.remember_testids(self.serial, self.app_version())
                return root
            except (subprocess.SubprocessError, ET.ParseError) as error:
                if attempt == 2:
                    raise RuntimeError("Không đọc được cây UI Android sau 3 lần thử.") from error
                time.sleep(0.4)

    def nodes(self):
        return [
            node.attrib for node in self.tree().iter("node")
            if node.get("package") == PACKAGE
        ]

    def wait(self, description, selector, attempts=4, timeout=None):
        """Đọc lại tới khi thấy. Giới hạn theo thời gian (mặc định 3s mỗi lượt, như nhịp
        uiautomator cũ) để helper nhanh không làm vòng chờ ngắn lại."""
        deadline = time.monotonic() + (timeout if timeout is not None else attempts * 3.0)
        while True:
            match = next(filter(selector, self.nodes()), None)
            if match:
                return match
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Không tìm thấy {description}")

    def tap(self, node):
        left, top, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
        self.run("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))

    def tap_until(self, description, target, expected, tries=3, wait_s=4.0):
        """Chạm ``target`` tới khi thấy ``expected`` (UI có thể bỏ qua chạm lúc đang chuyển cảnh)."""
        for attempt in range(tries):
            node = next(filter(expected, self.nodes()), None)
            if node:
                return node
            button = next(filter(target, self.nodes()), None)
            if button:
                self.tap(button)
            try:
                return self.wait(description, expected, timeout=wait_s)
            except RuntimeError:
                if attempt == tries - 1:
                    raise RuntimeError(f"Không mở được {description} sau {tries} lần chạm") from None

    def hold(self, node):
        left, top, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
        x, y = str((left + right) // 2), str((top + bottom) // 2)
        self.run("shell", "input", "swipe", x, y, x, y, "2100")

    def fill_time(self, node, value):
        self.tap(node)
        self.run("shell", "input", "keyevent", "123", *["67"] * len(node.get("text", "")))
        self.run("shell", "input", "text", value)

    def scroll_to(self, description, selector, swipes=6):
        """Cuộn xuống tới khi thấy hoặc hết danh sách, rồi cuộn ngược lên (danh sách có thể
        đang dừng ở giữa/cuối từ lần trước)."""
        width, height = map(int, re.search(r"(\d+)x(\d+)", self.run("shell", "wm", "size").splitlines()[-1]).groups())
        x = str(width // 2)
        downward = (x, str(height * 4 // 5), x, str(height // 3))
        upward = (x, str(height // 3), x, str(height * 4 // 5))
        for direction in (downward, upward):
            previous = None
            for attempt in range(swipes):
                nodes = self.nodes()
                match = next(filter(selector, nodes), None)
                if match:
                    return match
                signature = tuple(node.get("text", "") for node in nodes)
                if signature == previous:
                    break  # hết danh sách theo chiều này
                previous = signature
                self.run("shell", "input", "swipe", *direction, "350")
        raise RuntimeError(f"Không tìm thấy {description} sau khi cuộn")


def identified(test_id):
    return lambda node: (node.get("resource-id", "").rsplit("/", 1)[-1] == test_id
                         or test_id in node.get("artemis-ids", "").split())


def labeled(label):
    return lambda node: node.get("text", "").strip() == label


def labeled_ci(label):
    wanted = " ".join(label.split()).casefold()
    return lambda node: " ".join(node.get("text", "").split()).casefold() == wanted


def run_flow(device, account, house):
    login_account(device, account, house)
    switch_house(device, house)


def _confirm_house_dialog(device, house="", nodes=None):
    """Hộp thoại 'Nhà "<tên>" ...' (gợi ý chuyển nhà theo vị trí / nhà mesh).

    Chỉ bấm Xác nhận khi đó đúng là nhà tester yêu cầu; nhà khác thì bấm Huỷ để app ở lại
    nhà hiện tại. Trả True nếu đã xử lý một hộp thoại (màn hình sẽ đổi).
    """
    nodes = device.nodes() if nodes is None else nodes
    prompt = next((n.get("text", "") for n in nodes if re.search(r'nhà\s+"[^"]+"', n.get("text", ""), re.IGNORECASE)), "")
    if not prompt:
        return False
    named = re.search(r'nhà\s+"([^"]+)"', prompt, re.IGNORECASE).group(1)
    wanted = bool(house) and " ".join(named.split()).casefold() == " ".join(house.split()).casefold()
    button = next(filter(labeled("Xác nhận" if wanted else "Huỷ"), nodes), None) or next(
        filter(labeled("Hủy"), nodes), None)
    if button is None:
        return False
    device.tap(button)
    print(f"Hộp thoại gợi ý chuyển sang nhà {named}: {'Xác nhận' if wanted else 'Huỷ'}.", flush=True)
    return True


def _wait_main_screen(device, house="", timeout=None):
    """Chờ màn chính (có tab Menu), gạt các hộp thoại sau đăng nhập; báo lỗi đăng nhập ngay."""
    menu = identified("home-menu-tab")
    timeout = LOGIN_TIMEOUT_S if timeout is None else timeout
    deadline = time.monotonic() + timeout
    while True:
        nodes = device.nodes()
        if not _confirm_house_dialog(device, house, nodes):
            match = next(filter(menu, nodes), None)
            if match:
                return match
            error = next((n.get("text", "").strip() for n in nodes if re.search(
                r"không đúng|không tồn tại|thất bại|lỗi kết nối", n.get("text", ""), re.IGNORECASE)), "")
            if error:
                raise RuntimeError(f"Đăng nhập thất bại: app báo '{error}'.")
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Sau {timeout:.0f}s app vẫn chưa vào màn chính (không thấy tab Menu).")


def _menu_shows_account(device, account, swipes=4):
    """Tài khoản hiển thị ở đầu Menu. Menu có thể đang dừng ở cuối từ lần trước, nên cuộn
    lên đầu trước khi kết luận là tài khoản khác (kết luận sai = đăng xuất oan)."""
    width, height = map(int, re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).groups())
    x = str(width // 2)
    previous = None
    for _ in range(swipes):
        nodes = device.nodes()
        if any(map(labeled(account), nodes)):
            return True
        signature = tuple(node.get("text", "") for node in nodes)
        if signature == previous:
            return False  # đã ở đầu Menu
        previous = signature
        device.run("shell", "input", "swipe", x, str(height // 3), x, str(height * 4 // 5), "300")
    return any(map(labeled(account), device.nodes()))


def current_account(device):
    """Số điện thoại/email của tài khoản đang đăng nhập (đầu tab Menu)."""
    select_tab(device, "home-menu-tab")
    for _ in range(3):
        for node in device.nodes():
            text = node.get("text", "").strip()
            if re.fullmatch(r"\+?\d{3,12}|[^@\s]+@[^@\s]+", text):
                return text
        width, height = map(int, re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).groups())
        device.run("shell", "input", "swipe", str(width // 2), str(height // 3), str(width // 2), str(height * 4 // 5), "300")
    raise RuntimeError("Không đọc được tài khoản đang đăng nhập trên Menu.")


def scroll_to_top(device, swipes=6):
    """Cuộn danh sách đang mở về đầu (dừng khi màn hình không đổi)."""
    width, height = map(int, re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).groups())
    previous = None
    for _ in range(swipes):
        signature = tuple(node.get("text", "") for node in device.nodes())
        if signature == previous:
            return
        previous = signature
        device.run("shell", "input", "swipe", str(width // 2), str(height // 3), str(width // 2), str(height * 4 // 5), "250")


def home_top(device):
    """Trang chủ, cuộn về đầu (tên nhà ở góc trên)."""
    select_tab(device, "home-tab")
    scroll_to_top(device)


def current_house(device):
    """Tên nhà đang mở (góc trên trái Trang chủ)."""
    home_top(device)
    texts = [n for n in device.nodes() if n.get("text", "").strip()
             and ord(n.get("text").strip()[0]) < 0xE000]
    # (top, left): dòng trên cùng, rồi bên trái nhất.
    texts.sort(key=lambda n: tuple([int(v) for v in re.findall(r"\d+", n.get("bounds", ""))][1::-1]))
    if not texts:
        raise RuntimeError("Không đọc được tên nhà trên Trang chủ.")
    return texts[0].get("text").strip()


def login_account(device, account, house=""):
    """Đảm bảo app đang đăng nhập đúng ``account`` (chọn từ danh sách tài khoản đã lưu)."""
    device.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    menu = identified("home-menu-tab")

    def login(node):
        """Nút mở danh sách tài khoản đã lưu: testID, hoặc nút icon cùng hàng với ô số điện thoại
        (APK không testID: icon mũi tên này cũng có ở nút chọn ngôn ngữ nên phải theo vị trí)."""
        if identified("auth-saved-accounts")(node):
            return True
        icon = node.get("content-desc", "").strip()
        # Chỉ icon font (vùng Private Use); cờ 🇻🇳 cạnh ô số điện thoại là emoji, không phải nút này.
        if node.get("clickable") != "true" or not icon or not all(
                0xE000 <= ord(c) <= 0xF8FF or ord(c) >= 0xF0000 for c in icon):
            return False
        top, bottom = map(int, re.findall(r"\d+", node["bounds"])[1::2])
        for field in device.nodes():
            if not field.get("class", "").endswith("EditText") or field.get("password") == "true" \
                    or "•" in field.get("text", ""):
                continue
            f_top, f_bottom = map(int, re.findall(r"\d+", field["bounds"])[1::2])
            if f_top <= (top + bottom) / 2 <= f_bottom:
                return True
        return False

    def confirm_logout(node):
        """Nút "Đăng xuất" của hộp thoại xác nhận (không phải mục Đăng xuất của Menu).

        Nhận theo chính hộp thoại: đang có câu hỏi "…muốn đăng xuất…" và nút nằm dưới câu đó.
        Không dựa vào testID: trên APK không có testID, nút hộp thoại từng bị gắn nhầm id ảo
        ``menu-logout`` vì cùng chữ."""
        if identified("auth-logout-dialog-confirm")(node):
            return True
        if " ".join(node.get("content-desc", "").split()) != "Đăng xuất" or node.get("clickable") != "true":
            return False
        prompt = next((n for n in device.nodes() if "muốn đăng xuất" in n.get("text", "")), None)
        if prompt is None:
            return False
        return int(re.findall(r"\d+", node["bounds"])[1]) >= int(re.findall(r"\d+", prompt["bounds"])[3])

    def confirm_mesh():
        _confirm_house_dialog(device, house)

    confirm_mesh()
    entry = device.wait("màn Home, đăng nhập hoặc xác nhận đăng xuất",
                        lambda node: confirm_logout(node) or menu(node) or login(node))
    if confirm_logout(entry):
        device.tap(entry)
        entry = device.wait("màn đăng nhập sau đăng xuất", login)
    if menu(entry):
        device.tap(entry)
        if _menu_shows_account(device, account):
            print("Đã xác minh phiên đăng nhập sẵn.")
        else:
            device.tap(device.scroll_to("nút đăng xuất", identified("menu-logout")))
            device.tap(device.wait("xác nhận đăng xuất", confirm_logout))
            entry = device.wait("màn đăng nhập sau đăng xuất", login)

    if login(entry):
        # Màn đăng nhập vừa hiện có thể chưa nhận chạm (đang chuyển cảnh): chạm lại tới khi
        # danh sách tài khoản đã lưu mở ra.
        saved = device.tap_until("danh sách tài khoản đã lưu", login, labeled(account))
        device.tap(saved)
        device.tap(device.wait("nút đăng nhập", identified("auth-login-submit")))
        # Đăng nhập gọi server rồi tải nhà + thiết bị (đo được >15s), sau đó có thể hiện hộp
        # thoại gợi ý chuyển nhà che thanh tab: chờ theo thời gian và gạt hộp thoại.
        try:
            menu_node = _wait_main_screen(device, house)
        except RuntimeError as error:
            raise RuntimeError(f"Đăng nhập {account}: {error}") from error
        device.tap(menu_node)
        _wait_main_screen(device, house, timeout=10)  # hộp thoại có thể bật lên trễ
        if not _menu_shows_account(device, account):
            raise RuntimeError(f"Đã đăng nhập nhưng Menu không hiện tài khoản {account}.")
        print("Đã đăng nhập và xác minh tài khoản.")


def switch_house(device, house):
    """Chọn nhà ``house`` (không phân biệt hoa thường) trong Quản lý nhà, xác minh trên Home."""
    menu = identified("home-menu-tab")
    home = identified("home-tab")
    select_tab(device, "home-menu-tab")
    device.tap(device.scroll_to("Quản lý nhà", identified("menu-manage-houses")))
    device.wait("danh sách nhà", labeled("Danh sách"))
    target = device.scroll_to("nhà được yêu cầu", labeled_ci(house))
    house = target.get("text", house).strip()
    device.tap(target)
    _confirm_house_dialog(device, house)

    device.run("shell", "input", "keyevent", "4")
    device.wait("tab Menu sau khi chọn nhà", menu)
    # The home tab is the first sibling tab in the Hunonic navigator.
    nodes = device.nodes()
    home_node = next(filter(home, nodes), None)
    if home_node:
        device.tap(home_node)
    else:
        menu_node = next(filter(menu, nodes))
        left, top, right, bottom = map(int, re.findall(r"\d+", menu_node["bounds"]))
        device.run("shell", "input", "tap", str((right - left) // 2), str((top + bottom) // 2))
    try:
        device.wait("tên nhà được yêu cầu trên Home", labeled(house), timeout=4)
    except RuntimeError:
        scroll_to_top(device)  # Trang chủ có thể đang cuộn dở từ lần trước
        device.wait("tên nhà được yêu cầu trên Home", labeled(house))
    return house


def switch_card(tree, name, card_id=None):
    matches = []
    for node in tree.iter("node"):
        resource = node.get("resource-id", "").rsplit("/", 1)[-1]
        if node.get("package") != PACKAGE or not resource.startswith("device-card-"):
            continue
        if card_id is not None and resource != card_id:
            continue
        labels = {child.get("text", "").strip().casefold() for child in node.iter("node")}
        if name.casefold() not in labels:
            continue
        if labels & {"mất kết nối", "offline"}:
            state = "offline"
        else:
            states = labels & {"đang bật", "đang tắt"}
            state = states.pop() if len(states) == 1 else "unknown"
        matches.append((node.attrib, resource, state))
    if len(matches) > 1:
        raise RuntimeError("Trùng tên thiết bị trên màn hình. Mở đúng phòng trước khi chạy.")
    return matches[0] if matches else None


def toggle_power(device, action, name):
    set_switch_power(device, action, name)
    print(f"PASS: đã xác minh {name} đang {action.casefold()}.")


def set_switch_power(device, action, name, card_id=None):
    if re.search(r"\b(?:sau đó|rồi|và tắt|và bật)\b", name, re.IGNORECASE):
        raise RuntimeError("Mỗi lượt cần một thiết bị và một trạng thái đích.")
    wanted = f"đang {action.casefold()}"
    tree = device.tree()
    match = switch_card(tree, name, card_id)
    if not match and card_id is None:
        alias = re.fullmatch(r"công tắc\s+(\S+)", name, re.IGNORECASE)
        if alias and not alias.group(1).isdecimal():
            match = switch_card(tree, alias.group(1))
            if match:
                name = alias.group(1)
    if not match:
        raise RuntimeError("Không tìm thấy thẻ có Test ID và đúng tên. Hãy mở danh sách chứa thiết bị và kiểm tra bản APK.")
    node, card_id, state = match
    if state == "offline":
        raise RuntimeError("OFFLINE: thiết bị mất kết nối.")
    if state == wanted:
        return name, card_id
    if state == "unknown" or node.get("enabled") != "true" or node.get("clickable") != "true":
        raise RuntimeError("Không xác định được trạng thái hoặc thẻ hiện không thao tác được.")
    device.tap(node)
    for _ in range(4):
        updated = switch_card(device.tree(), name, card_id)
        if updated and updated[2] == "offline":
            raise RuntimeError("OFFLINE: thiết bị mất kết nối sau thao tác.")
        if updated and updated[2] == wanted:
            return name, card_id
    raise RuntimeError("Không xác minh được trạng thái sau thao tác.")


def cycle_power(device, name, count):
    card_id = None
    for index in range(1, int(count) + 1):
        name, card_id = set_switch_power(device, "bật", name, card_id)
        set_switch_power(device, "tắt", name, card_id)
        print(f"Đã xác minh chu kỳ {index}/{count}: {name} bật rồi tắt.")
    print(f"PASS: {name} hoàn thành {count} chu kỳ, trạng thái cuối đang tắt.")


def run_device_action(device, workflow, target, option):
    """Select one device action without vision/LLM.

    These KB workflows describe branches of the shared SelectDevice screen,
    therefore the caller must already have opened that screen.  We match the
    dynamic record id and its visible name, then select the stable sheet index.
    """
    rows = []
    for row in device.tree().iter("node"):
        resource = row.get("resource-id", "").rsplit("/", 1)[-1]
        if row.get("package") != PACKAGE or not resource.startswith("device-picker-item-"):
            continue
        labels = {child.get("text", "").strip().casefold() for child in row.iter("node")}
        if target.casefold() in labels:
            rows.append(row.attrib)
    if len(rows) != 1:
        raise RuntimeError("Cần đúng một item có Test ID và đúng tên trên màn Chọn thiết bị.")
    device.tap(rows[0])

    index = int(option)
    candidates = [
        f"bottom-sheet-option-{index}",
        f"action-sheet-option-{index}",
    ]
    nodes = device.nodes()
    selected = next((node for test_id in candidates for node in nodes if identified(test_id)(node)), None)
    if selected is not None:
        if selected.get("enabled") != "true" or selected.get("clickable") != "true":
            raise RuntimeError("Option hành động hiện không thao tác được.")
        device.tap(selected)
    elif index:
        raise RuntimeError("Thiết bị không mở sheet nhưng lựa chọn yêu cầu khác 0.")

    # Some families commit immediately; others retain the shared picker.
    done = next(filter(identified("device-picker-done"), device.nodes()), None)
    if done and done.get("enabled") == "true" and done.get("clickable") == "true":
        device.tap(done)
    print(f"PASS: {workflow} đã chọn đúng bản ghi {target}, option {index}.")


def alarm_rows(device):
    rows = {}
    for row in device.tree().iter("node"):
        resource = row.get("resource-id", "").rsplit("/", 1)[-1]
        if row.get("package") != PACKAGE or not resource.startswith("alarm-row-"):
            continue
        labels = [child.get("text", "").strip() for child in row.iter("node")]
        labels.extend(
            child_id for child in row.iter("node")
            if (child_id := child.get("resource-id", "").rsplit("/", 1)[-1]).startswith("alarm-icon-storage-")
        )
        rows[resource] = (row.attrib, labels)
    return rows


def detail_item(device, card_node, description, selector):
    """Giữ thẻ thiết bị rồi lấy mục ``selector`` (Hẹn giờ, Lịch sử…) trong Chi tiết thiết bị.

    Phần lớn thiết bị: giữ thẻ → Chi tiết thiết bị. DALI (GACHDaliMaster…) giữ thẻ mở màn điều
    khiển (độ sáng, chủ đề LED); Chi tiết thiết bị nằm sau nút cài đặt góc trên phải (đo 03/12/2026).
    """
    device.hold(card_node)
    try:
        return device.wait(description, selector, timeout=3)
    except RuntimeError:
        pass
    if not any(n.get("text", "").strip() == "Chi tiết thiết bị" for n in device.nodes()):
        width = int(re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).group(1))
        corner = [n for n in device.nodes() if n.get("clickable") == "true" and n.get("bounds")
                  and (b := list(map(int, re.findall(r"\d+", n["bounds"])))) and b[0] > width * 0.8 and b[3] < 200]
        if corner:
            device.tap(min(corner, key=lambda n: int(re.findall(r"\d+", n["bounds"])[1])))
            device.wait("màn Chi tiết thiết bị", labeled("Chi tiết thiết bị"))
    return device.scroll_to(description, selector)


def open_timer_list(device, name):
    """Từ màn có thẻ của ``name`` (hoặc đang ở danh sách hẹn giờ của nó) → danh sách Hẹn giờ."""
    tree = device.tree()
    if timer_list_matches(tree, name):
        return
    card = switch_card(tree, name)
    if not card:
        raise RuntimeError(f"Không thấy thẻ {name} để mở Hẹn giờ.")
    device.tap(detail_item(device, card[0], "mục Hẹn giờ", identified("device-timers")))
    device.wait("alarm-add", identified("alarm-add"))
    if not timer_list_matches(device.tree(), name):
        raise RuntimeError(f"Danh sách hẹn giờ đang mở không phải của {name}.")


def timer_snapshot(device, swipes=5):
    """Mọi lịch trên danh sách Hẹn giờ đang mở: {khoá hàng: nhãn}, cuộn tới hết rồi về đầu."""
    width, height = map(int, re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).groups())
    found = {}
    time.sleep(0.8)  # danh sách hiện dần sau khi nút Thêm đã có
    for _ in range(swipes):
        rows = alarm_rows(device)
        new = set(rows) - set(found)
        found.update({key: labels for key, (_, labels) in rows.items()})
        if not new:
            break
        device.run("shell", "input", "swipe", str(width // 2), str(height * 3 // 4), str(width // 2), str(height // 3), "300")
    if len(found) > len(alarm_rows(device)):
        scroll_to_top(device)
    return found


def delete_timer_rows(device, keys):
    """Xoá từng lịch theo khoá hàng (alarm-row-...) trên danh sách đang mở. Trả về khoá đã xoá."""
    deleted = []
    for key in keys:
        node = None
        for _ in range(2):
            try:
                node = device.scroll_to(f"lịch {key}", identified(key))
                break
            except RuntimeError:
                scroll_to_top(device)
        if node is None:
            continue  # không còn trên danh sách
        device.tap(node)
        device.tap(device.wait("alarm-delete", identified("alarm-delete")))
        device.tap(device.wait("alarm-delete-dialog-confirm", identified("alarm-delete-dialog-confirm")))
        device.wait("alarm-add", identified("alarm-add"))
        deleted.append(key)
    time.sleep(0.8)
    remaining = set(keys) & set(timer_snapshot(device))
    if remaining:
        raise RuntimeError(f"Còn {len(remaining)} lịch chưa xoá được: {', '.join(sorted(remaining))}.")
    return deleted


def run_press_scene(device, name, action, target):
    def press(test_id):
        device.tap(device.wait(test_id, identified(test_id)))

    def matching_rows(prefix, label):
        return [
            row.attrib for row in device.tree().iter("node")
            if row.get("package") == PACKAGE and row.get("resource-id", "").rsplit("/", 1)[-1].startswith(prefix)
            and any(child.get("text", "").strip().casefold() == label.casefold() for child in row.iter("node"))
        ]

    select_tab(device, "scenes-tab")
    if matching_rows("scene-open-", name):
        raise RuntimeError("Tên ngữ cảnh đã có trên danh sách đang hiển thị.")
    press("scene-create")
    press("scene-create-press-custom")
    press("scene-name")
    device.run("shell", "input", "text", name.replace(" ", "%s"))
    device.wait("tên ngữ cảnh đã nhập", lambda node: identified("scene-name")(node) and node.get("text") == name)
    device.run("shell", "input", "keyevent", "4")
    press("scene-add-action")
    press("scene-action-device")

    rows = matching_rows("device-picker-item-", target)
    if len(rows) != 1:
        raise RuntimeError("Cần đúng một thiết bị khớp tên trên màn hình chọn.")
    picker_id = rows[0]["resource-id"]
    wanted = action.casefold()
    for attempt in range(3):
        picked = next((
            row for row in device.tree().iter("node")
            if row.get("resource-id") == picker_id and row.get("package") == PACKAGE
        ), None)
        if picked is None:
            raise RuntimeError("Không xác minh được hành động của thiết bị đã chọn.")
        labels = {child.get("text", "").strip().casefold() for child in picked.iter("node")}
        states = labels & {"bật", "tắt", "không chọn", "chưa chọn"}
        if wanted in states:
            break
        if attempt == 2:
            raise RuntimeError("Thiết bị chưa hỗ trợ chọn hành động này bằng Test ID.")
        device.tap(picked.attrib)
        time.sleep(0.6)
    press("device-picker-done")
    press("scene-save")
    for _ in range(4):
        if len(matching_rows("scene-open-", name)) == 1:
            print(f"PASS: đã thấy ngữ cảnh mới {name} trong danh sách.")
            return
    raise RuntimeError("Chưa xác minh được ngữ cảnh mới. Kiểm tra danh sách trước khi chạy lại.")


def alarm_row_matches(key, labels, requested_time, action_label, storage):
    labels = {label.strip().removeprefix("-").strip().casefold() for label in labels}
    source = key.removeprefix("alarm-row-").partition("_")[0]
    storage_icons = labels & {"alarm-icon-storage-server", "alarm-icon-storage-device"}
    if storage_icons:
        storage_matches = storage_icons == {
            "alarm-icon-storage-server" if storage == "server" else "alarm-icon-storage-device"
        }
    else:
        storage_matches = source in {"server": {"server"}, "thiết bị": {"lan", "off"}}.get(storage, set())
    return (
        (not requested_time or requested_time in labels)
        and (not action_label or action_label.casefold() in labels)
        and (not storage or storage_matches)
    )


def timer_list_matches(tree, name):
    nodes = [node.attrib for node in tree.iter("node") if node.get("package") == PACKAGE]
    title = f"Hẹn giờ {name}".casefold()
    return any(map(identified("alarm-add"), nodes)) and any(
        node.get("text", "").strip().casefold() == title for node in nodes
    )


# Tiêu đề các action sheet / bottom sheet chọn hành động: form hẹn giờ ("Chọn hành động") và màn
# chọn thiết bị của ngữ cảnh cho DALI, cửa… ("Chọn trạng thái", đo 03/12/2026 trên nhà có DALI).
SHEET_TITLES = {"chọn hành động", "chọn trạng thái"}
# Lựa chọn mở hộp thoại thanh trượt: nhãn lựa chọn → các thanh trượt trong hộp thoại.
SLIDER_OPTIONS = {
    "cài độ sáng": ("Độ sáng",),
    "cài độ ấm": ("Độ ấm",),
    "cài độ ấm và độ sáng": ("Độ sáng", "Độ ấm"),
}


def parse_action(action):
    """"bật" → ("bật", {}); "độ sáng 40%" → ("cài độ sáng", {"Độ sáng": 40});
    "độ sáng 40% độ ấm 30%" → ("cài độ ấm và độ sáng", {...}). Nhãn khác giữ nguyên."""
    text = " ".join(str(action).split()).casefold()
    values = {}
    for label in ("Độ sáng", "Độ ấm"):
        match = re.search(rf"{label.casefold()}\s*:?\s*(\d{{1,3}})\s*%?", text)
        if match:
            values[label] = max(0, min(100, int(match.group(1))))
    if not values:
        return text, {}
    option = ("cài độ ấm và độ sáng" if len(values) == 2
              else "cài độ sáng" if "Độ sáng" in values else "cài độ ấm")
    return option, values


def _percent_beside(device, label):
    """(nút "NN%" cùng hàng thanh trượt của ``label``, giá trị) trong hộp thoại đang mở."""
    deadline = time.monotonic() + 4  # hộp thoại hiện sau khi sheet đóng (~0,5s)
    while True:
        nodes = device.nodes()
        head = next((n for n in nodes if n.get("text", "").strip() == label), None)
        if head is not None or time.monotonic() >= deadline:
            break
        time.sleep(0.3)
    if head is None:
        raise RuntimeError(f"Không thấy thanh trượt {label}.")
    top = int(re.findall(r"\d+", head["bounds"])[1])
    below = [n for n in nodes if re.fullmatch(r"\d{1,3}%", n.get("text", "").strip())
             and int(re.findall(r"\d+", n["bounds"])[1]) > top]
    if not below:
        raise RuntimeError(f"Không đọc được % của {label}.")
    node = min(below, key=lambda n: int(re.findall(r"\d+", n["bounds"])[1]))
    return node, int(node["text"].strip().rstrip("%"))


def set_slider(device, label, percent, attempts=4):
    """Kéo thanh trượt ``label`` (Độ sáng / Độ ấm) tới ``percent`` ±2, đọc lại số % sau mỗi lần kéo.

    Thanh trượt không có node trợ năng; chỉ có ô "NN%" bên phải cùng hàng. Đo trên SM-A066B
    (720px): tâm nút trượt ở 0% là x≈147 (0,204·rộng), mép phải ray ≈ trái ô % − 35.
    """
    width = int(re.search(r"(\d+)x(\d+)", device.run("shell", "wm", "size").splitlines()[-1]).group(1))
    for _ in range(attempts):
        node, current = _percent_beside(device, label)
        if abs(current - percent) <= 2:
            return current
        left_box, top, _, bottom = map(int, re.findall(r"\d+", node["bounds"]))
        start, end = round(width * 0.204), left_box - 35
        y = (top + bottom) // 2
        x = lambda p: str(round(start + (end - start) * p / 100))  # noqa: E731
        device.run("shell", "input", "swipe", x(current), str(y), x(percent), str(y), "600")
        time.sleep(0.6)
    node, current = _percent_beside(device, label)
    if abs(current - percent) > 2:
        raise RuntimeError(f"Không kéo được {label} tới {percent}% (đang {current}%).")
    return current


def confirm_dialog(device):
    """Bấm "Lưu lại" của hộp thoại thanh trượt (không phải nút Lưu của form phía sau)."""
    buttons = [n for n in device.nodes() if n.get("clickable") == "true"
               and n.get("content-desc", "").strip() == "Lưu lại" and not identified("alarm-save")(n)]
    if not buttons:
        raise RuntimeError("Không thấy nút Lưu lại của hộp thoại.")
    device.tap(min(buttons, key=lambda n: int(re.findall(r"\d+", n["bounds"])[1])))
    time.sleep(0.6)


def choose_action(device, action):
    """Chọn ``action`` trong sheet đang mở; lựa chọn có thanh trượt thì kéo tới giá trị rồi Lưu lại.
    Trả về nhãn sẽ hiện trên danh sách/màn sửa, vd "bật" hoặc "độ sáng 38%"."""
    option, values = parse_action(action)
    picked = sheet_option(device, option)
    if picked not in SLIDER_OPTIONS:
        return picked
    if not values:
        raise RuntimeError(f"'{action}' cần giá trị %, vd \"độ sáng 40%\".")
    shown = {label: set_slider(device, label, values[label]) for label in SLIDER_OPTIONS[picked] if label in values}
    confirm_dialog(device)
    return " ".join(f"{label.casefold()} {value}%" for label, value in shown.items())


def sheet_option(device, label):
    """Bấm lựa chọn có nhãn đúng `label` trong action sheet đang mở (ActionSheetCustom)."""
    wanted = label.casefold()
    deadline = time.monotonic() + 6

    def ids(row):
        return [row.get("resource-id", "").rsplit("/", 1)[-1], *row.get("artemis-ids", "").split()]

    while True:
        tree = device.tree()
        nodes = [row for row in tree.iter("node") if row.get("package") == PACKAGE]
        # Hàng của sheet: action-sheet-option-<i>, hoặc testID riêng mà RegimesAlarm gắn cho một số
        # lựa chọn (alarm-action-on/off). "alarm-action" (ô Hành động của form) không phải hàng sheet.
        rows = [row for row in nodes if any(i.startswith(("action-sheet-option-", "bottom-sheet-option-"))
                                            or (i.startswith("alarm-action-") and i != "alarm-action") for i in ids(row))]
        if not rows:
            # APK không có testID: lấy các hàng bấm được trong khối sheet chứa tiêu đề
            # "Chọn hành động" (không lấy công tắc "Chạy hẹn giờ sau khi thiết bị online"
            # của form phía sau sheet).
            parent = {child: node for node in tree.iter() for child in node}
            node = next((row for row in nodes if row.get("text", "").strip().casefold() in SHEET_TITLES), None)
            while node is not None:
                clickable = [row for row in node.iter("node") if row.get("clickable") == "true"]
                if len(clickable) >= 2:
                    rows = clickable
                    break
                node = parent.get(node)
        for row in rows:
            texts = [child.get("text", "").strip() for child in row.iter("node")]
            if any(text.casefold() == wanted for text in texts) or row.get("content-desc", "").strip().casefold() == wanted:
                device.tap(row.attrib)
                return wanted
        if rows:
            options = sorted({child.get("text", "").strip() for row in rows for child in row.iter("node")} - {""})
            raise RuntimeError(f"Action sheet không có lựa chọn '{label}' (có: {', '.join(options)}).")
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Không thấy action sheet để chọn '{label}'.")


def run_timer(device, workflow, name, existing_time, new_time, action, storage):
    def element(test_id):
        return device.wait(test_id, identified(test_id))

    def press(test_id):
        device.tap(element(test_id))

    def option(test_id):
        for row in device.tree().iter("node"):
            if row.get("package") == PACKAGE and identified(test_id)(row.attrib):
                label = next((child.get("text", "").strip() for child in row.iter("node") if child.get("text", "").strip()), "")
                if label:
                    device.tap(row.attrib)
                    return label.casefold()
        raise RuntimeError(f"Không đọc được lựa chọn {test_id}.")

    tree = device.tree()
    short = re.fullmatch(r"công tắc\s+(\S+)", name, re.IGNORECASE)
    alias = short.group(1) if short and not short.group(1).isdecimal() else None
    if not timer_list_matches(tree, name) and alias and timer_list_matches(tree, alias):
        name = alias

    if not timer_list_matches(tree, name):
        card = switch_card(tree, name)
        if not card and alias and (candidate := switch_card(tree, alias)):
            name, card = alias, candidate
        if not card:
            raise RuntimeError("Mở màn hình có thẻ Test ID của đúng thiết bị trước khi chạy.")
        if card[2] == "offline" and storage == "thiết bị":
            raise RuntimeError("OFFLINE: không thể xác minh lưu trực tiếp lên thiết bị.")
        device.tap(detail_item(device, card[0], "mục Hẹn giờ", identified("device-timers")))
    element("alarm-add")
    if not timer_list_matches(device.tree(), name):
        raise RuntimeError("Chưa xác minh được danh sách hẹn giờ thuộc đúng thiết bị.")
    before = alarm_rows(device)
    if workflow == "timer.create_device_timer":
        # The list renders existing rows progressively. Include rows revealed
        # just after the Add button appears in the pre-save baseline.
        before.update(alarm_rows(device))
    selected = None
    if existing_time:
        matches = [key for key, (_, labels) in before.items() if existing_time in labels]
        if len(matches) != 1:
            raise RuntimeError("Cần đúng một lịch hiển thị khớp giờ đã yêu cầu.")
        selected = matches[0]
        device.tap(before[selected][0])
        element("alarm-save")
    else:
        press("alarm-add")
        element("alarm-save")

    expected_action = ""
    expected_time = new_time
    if workflow == "timer.delete_device_timer":
        press("alarm-delete")
        press("alarm-delete-dialog-confirm")
    else:
        if storage:
            press("alarm-storage")
            storage_id = "alarm-storage-server" if storage == "server" else "alarm-storage-device"
            element(storage_id)
            press(storage_id)
        if new_time:
            time_input = device.scroll_to("ô giờ hẹn", identified("alarm-time"))
            if time_input.get("text") != new_time:
                device.fill_time(time_input, new_time)
                # Bản APK có nút xác nhận giờ thì bấm; bản không có (đo 01/12/2026 trên
                # SM-A066B) nhận giờ khi nhấn Enter trên bàn phím.
                apply = next(filter(identified("alarm-time-apply"), device.nodes()), None)
                if apply:
                    device.tap(apply)
                else:
                    device.run("shell", "input", "keyevent", "66")
                device.wait("giờ đã nhập", lambda node: identified("alarm-time")(node) and node.get("text") == new_time)
        if action:
            device.tap(device.scroll_to("mục Hành động", identified("alarm-action")))
            if action in {"bật", "tắt"}:
                action_id = "alarm-action-on" if action == "bật" else "alarm-action-off"
                try:
                    device.wait(action_id, identified(action_id), timeout=3)
                    expected_action = option(action_id)
                except RuntimeError:
                    # Các action sheet riêng theo loại (cầu thang, liên kết cảm biến, DALI...)
                    # trong RegimesAlarm.js không gắn testID cho lựa chọn: chọn theo nhãn.
                    expected_action = sheet_option(device, action)
            else:
                # Hành động khác (vd DALI "độ sáng 40%", "Khoá trẻ em"): theo nhãn, có thanh trượt thì kéo.
                expected_action = choose_action(device, action)
        if not expected_time:
            for node in device.nodes():
                if identified("alarm-time")(node):
                    observed = node.get("text", "").strip()
                    if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", observed):
                        expected_time = observed
                    break
        print(f"Xác minh sau lưu: lịch trước đó={sorted(before)}, giờ={expected_time or 'không đọc được'}, "
              f"hành động={expected_action or 'mặc định'}, nơi lưu={storage or 'mặc định'}.")
        press("alarm-save")

    element("alarm-add")
    for _ in range(4):
        after = alarm_rows(device)
        if workflow == "timer.delete_device_timer" and selected not in after:
            print("PASS: danh sách hiển thị không còn lịch đã xóa.")
            return
        if workflow != "timer.delete_device_timer":
            candidates = ({selected} & after.keys()) if selected else (after.keys() - before.keys())
            matches = [
                key for key in candidates
                if alarm_row_matches(key, after[key][1], expected_time, expected_action, storage)
            ]
            if len(matches) == 1:
                print(f"PASS: đã xác minh {matches[0]} và các trường được yêu cầu trên danh sách.")
                return matches[0]
            print(f"Đối chiếu danh sách: dòng ứng viên={sorted(candidates)}, khớp={sorted(matches)}.")
    raise RuntimeError("Chưa xác minh được thay đổi trong danh sách. Kiểm tra app trước khi chạy lại.")


if __name__ == "__main__":
    started = time.monotonic()
    try:
        adb, serial, workflow, *arguments = sys.argv[1:]
        device = Device(adb, serial)
        store = recipes()
        draft = os.getenv("ARTEMIS_RECIPE_DRAFT") == "1"
        recipe = store.draft_recipe(workflow) if draft else store.verified_recipe(workflow)
        if draft and not recipe:
            raise RuntimeError("Không có bản nháp recipe để chạy thử.")
        if recipe:
            label = "bản nháp" if draft else "đã duyệt"
            print(f"Nguồn: recipe {workflow} ({label}, mã {store.recipe_hash(recipe)})")
            summary = store.RecipeRunner(device).run(recipe, store.parse_slot_arguments(arguments))
            if summary["skipped"]:
                print(f"PASS: recipe {workflow}: màn hình đích đã hiển thị sẵn.")
            else:
                print(f"PASS: recipe {workflow}: {summary['steps']} bước đã chạy và xác minh.")
        elif workflow == "program":
            try:
                import hunonic_program as program_module
            except ImportError:
                from apps.test_console import hunonic_program as program_module
            program = json.loads(Path(arguments[0]).read_text(encoding="utf-8"))
            program_module.Runner(sys.modules[__name__], device, serial).run(program)
        elif workflow in SCENARIO_WORKFLOWS:
            run_scenario(device, workflow, arguments)
        elif workflow == "device.toggle_power":
            if arguments[0] == "chu kỳ":
                cycle_power(device, *arguments[1:])
            else:
                toggle_power(device, *arguments)
        elif workflow == "home.switch_house":
            run_flow(device, *arguments)
            print("PASS: đã xác minh tài khoản và nhà được yêu cầu.")
        elif workflow in TAB_WORKFLOWS:
            open_tab(device, TAB_WORKFLOWS[workflow])
        elif workflow in MENU_WORKFLOWS:
            open_menu_screen(device, *MENU_WORKFLOWS[workflow])
        elif workflow in DIRECT_WORKFLOWS:
            open_direct_screen(device, *DIRECT_WORKFLOWS[workflow])
        elif workflow == "scene.create_press":
            run_press_scene(device, *arguments)
        elif workflow in DEVICE_ACTION_WORKFLOWS:
            run_device_action(device, workflow, *arguments)
        elif workflow in TIMER_WORKFLOWS:
            run_timer(device, workflow, *arguments)
        else:
            raise RuntimeError("Workflow chưa có bộ thực thi Test ID.")
    except (RuntimeError, subprocess.SubprocessError, ET.ParseError) as error:
        print(f"FAIL: {error}")
        sys.exit(1)
    finally:
        llm = ("LLM: chỉ ở bước agent (chi phí trên console)" if sys.argv[3:4] == ["program"]
               else "LLM: 0 lượt, 0 token")
        print(f"Thời gian kịch bản: {time.monotonic() - started:.2f}s · {llm}")
