# Mô phỏng thiết bị Hunonic từ mã nguồn app

Chạy chính mã JS của app (`~/Developer/app-hunonic`, đổi bằng `HUNONIC_APP_DIR`) trong Node để biết,
cho **mọi root_type**, mà không cần thiết bị thật:

- form hẹn giờ và các lựa chọn của ô Hành động (`RegimesAlarm.handlePressActionSheet` + các `options`);
- lệnh MQTT/LAN app gửi khi bật/tắt kênh 1, 2 (`HandlerDevice.turnListDevice`);
- vòng nhãn khi chạm thiết bị trong màn chọn của ngữ cảnh, hoặc sheet/màn riêng mà app mở
  (`ListDeviceSelect.handleSelectDevice` + `getNameStatusSelect`).

```sh
node tools/hunonic_sim/profiles.js > kb/hunonic-device-profiles.json
.venv/bin/python apps/test_console/device_profiles.py --markdown > kb/hunonic-device-coverage.md
.venv/bin/python -m pytest -q tests/unit/test_device_profiles_sim.py
```

Chạy lại khi app đổi luồng hẹn giờ/ngữ cảnh hoặc thêm root_type.

Cách nạp (`load_app.js`, `extract.js`): Babel của app, import lazy như Metro. Mọi module React
Native, native, Redux, API và MQTT là stub, `translate` đọc `vi.json`. Hàm nằm trong component
được cắt ra và chạy trong phạm vi import của file đó. Tên tự do (ref, state) là "đầu dò", ghi lại
sheet nào được `.open()`, màn nào được `navigate`.

`kb/hunonic-device-types.json` ghi `type` mà server gán cho từng root_type (switch, sdoor, mos…).
File này lấy từ danh sách API (`scratch/types_from_api.py`), vì nhãn trong màn chọn phụ thuộc `type`.

Giới hạn:
- Thiết bị mô phỏng dùng firmware mới nhất (`version` 9999). Nhánh cho firmware cũ không được thử.
- Gateway giả không có phiên bản, nên lệnh gộp mesh/DALI (1002) không được sinh. Bộ giải mã vẫn
  đọc dạng `dev[]` giống 998.
- Lựa chọn của cổng (`gate`, `gatev2`, `wsgate`) do từng thiết bị cấu hình (`data_extra.gate_info`),
  nên không có danh sách cố định.
