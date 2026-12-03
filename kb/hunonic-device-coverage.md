# Hỗ trợ theo root_type (mô phỏng từ mã app)

Tạo bằng `node tools/hunonic_sim/profiles.js > kb/hunonic-device-profiles.json` rồi `.venv/bin/python apps/test_console/device_profiles.py --markdown > kb/hunonic-device-coverage.md`.
Không chạy trên máy: mỗi dòng là kết quả chạy chính hàm JS của app và kiểm bằng `tests/unit/test_device_profiles_sim.py`.

| root_type | Hẹn giờ bật | Lựa chọn hẹn giờ | Lệnh bật/tắt | ĐK tự động: bật | HĐ tự động: bật |
|---|---|---|---|---|---|
| `CAMERA_RS` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectRsCamera.show) | sheet: chạm mở sheet riêng (refSelectRsCamera.show) |
| `GACHDaliMaster` | theo nhãn | Bật, Tắt, Cài độ ấm, Cài độ sáng, Cài độ ấm và độ sáng | lan-610, lan-612 | sheet: chạm mở sheet 'Chọn trạng thái' (quan sát trên máy) | sheet: chạm mở sheet 'Chọn trạng thái' (quan sát trên máy) |
| `GACHLedHT` | theo nhãn | Bật, Tắt, Điều khiển độ sáng, Điều khiển màu sắc RGB, Cài chủ đề | mqtt-action | sheet: chạm mở sheet riêng (refSelectLedHT) | sheet: chạm mở sheet riêng (refSelectLedHT) |
| `GACHSwDled6` | theo nhãn | Bật, Tắt, Cài độ ấm, Cài độ sáng, Cài độ ấm và độ sáng | lan-612, lan-617 | sheet: chạm mở sheet 'Chọn trạng thái' (quan sát trên máy) | sheet: chạm mở sheet 'Chọn trạng thái' (quan sát trên máy) |
| `GACHWswc` | Test ID | Bật, Tắt | lan-50 | 1 chạm | 1 chạm |
| `GACHmos` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) |
| `GACHmosv2` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) |
| `GACHocs` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Mở cửa → Đóng cửa → Không chọn) | missing: vòng nhãn không có 'bật' (Mở cửa → Đóng cửa → Không chọn) |
| `GACHocsv2` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Mở cửa → Đóng cửa → Không chọn) | missing: vòng nhãn không có 'bật' (Mở cửa → Đóng cửa → Không chọn) |
| `GACHsdoor1` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa, Mở cửa theo phần trăm | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `GACHshock` | Test ID | Bật, Tắt | lan-50 | sheet: chạm mở sheet riêng (refSelectSwshock.show) | 1 chạm |
| `GACHsms` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k |
| `GACHsmsv2` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k |
| `GACHths` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (ModalSelectOptionThsSensorRef) | sheet: chạm mở sheet riêng (ModalSelectOptionThsSensorRef) |
| `GACHwsL` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | lan-998 | 1 chạm | 1 chạm |
| `GACHwsM` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | lan-998 | 1 chạm | 1 chạm |
| `GACHwswitch` | Test ID | Bật, Tắt | lan-50 | 1 chạm | 1 chạm |
| `GACHwswitchcsl` | Test ID | Bật, Tắt | lan-50 | 1 chạm | 1 chạm |
| `atmfph` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectATM.show) | sheet: chạm mở sheet riêng (refSelectATM.show) |
| `atmwifi` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectATM.show) | sheet: chạm mở sheet riêng (refSelectATM.show) |
| `atmwifiv2` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectATM.show) | sheet: chạm mở sheet riêng (refSelectATM.show) |
| `atmwifiv3` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectAtmV3.show) | sheet: chạm mở sheet riêng (refSelectAtmV3.show) |
| `atmwifiv4` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectATM.show) | sheet: chạm mở sheet riêng (refSelectATM.show) |
| `blindwifi` | LLM (form hẹn giờ dạng blind_slider) |  | — | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c |
| `blindwifiv2` | LLM (form hẹn giờ dạng blind_slider) |  | — | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c |
| `blindwifiv3` | LLM (form hẹn giờ dạng blind_slider) |  | — | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c |
| `buoy` | theo nhãn | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em, Bật chế độ tự động | mqtt-action | sheet: chạm mở sheet riêng (refSelectBuoy.show) | missing: vòng nhãn không có 'bật' (Bật công tắc → Tắt công tắc → Khôn |
| `camera` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `camera2v` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Phát hiện chuyển động → Không chọn | missing: vòng nhãn không có 'bật' (Phát hiện chuyển động → Không chọn |
| `daticbs` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `daticbsv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `dled` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `dledft62` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `duhalled` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `ekmeter` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | — | sheet: chạm mở sheet riêng (refSelectEkMeter.show) | sheet: chạm mở sheet riêng (refSelectEkMeter.show) |
| `ekmeterv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | — | sheet: chạm mở sheet riêng (refSelectEkMeter.show) | sheet: chạm mở sheet riêng (refSelectEkMeter.show) |
| `ekmeterv3` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | — | sheet: chạm mở sheet riêng (refSelectEkMeter.show) | sheet: chạm mở sheet riêng (refSelectEkMeter.show) |
| `elmeter` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectElMeter.show) | sheet: chạm mở sheet riêng (refSelectElMeter.show) |
| `elmeterv2` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectElMeter.show) | sheet: chạm mở sheet riêng (refSelectElMeter.show) |
| `elmeterv3` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectElMeter.show) | sheet: chạm mở sheet riêng (refSelectElMeter.show) |
| `fanac` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `fanacir` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `fanacv2` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `fandc` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `faniracv2` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `fanproacv2` | LLM (form hẹn giờ dạng fan_oem) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanOEM.show) | screen: chạm mở màn riêng (màn KEY_NAV_FAN_COLLECTION_SCREEN) |
| `fanwifi` | LLM (không có hành động 'bật' (có: Tắt, Phe phẩy, Mức 1) | Tắt, Phe phẩy, Mức 1, Mức 2, Mức 3 | mqtt-action | sheet: chạm mở sheet riêng (refSelectFanWifi.show) | sheet: chạm mở sheet riêng (refSelectFanWifi.show) |
| `gate` | LLM (không có hành động 'bật' (có: app dựng theo cấu hì) |  | — | missing: vòng nhãn không có 'bật' (không đổi) | missing: vòng nhãn không có 'bật' (không đổi) |
| `gate_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gate_ble_v2` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatehun` | LLM (không có hành động 'bật' (có: Mở cả 2 cánh, Đóng c) | Mở cả 2 cánh, Đóng cả 2 cánh, Dừng, Mở cánh 1, Đóng cánh 1 | — | sheet: chạm mở sheet riêng (refSelectGate.show) | sheet: chạm mở sheet riêng (refSelectGate.show) |
| `gatehun_stm` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatehunv2_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatehuv2` | LLM (không có hành động 'bật' (có: Mở cả 2 cánh, Đóng c) | Mở cả 2 cánh, Đóng cả 2 cánh, Dừng, Mở cánh 1, Đóng cánh 1 | — | sheet: chạm mở sheet riêng (refSelectGate.show) | sheet: chạm mở sheet riêng (refSelectGate.show) |
| `gatehuwf` | LLM (không có hành động 'bật' (có: Mở cả 2 cánh, Đóng c) | Mở cả 2 cánh, Đóng cả 2 cánh, Dừng, Mở cánh 1, Đóng cánh 1 | — | sheet: chạm mở sheet riêng (refSelectGate.show) | sheet: chạm mở sheet riêng (refSelectGate.show) |
| `gatehuwfv2` | LLM (không có hành động 'bật' (có: Mở cả 2 cánh, Đóng c) | Mở cả 2 cánh, Đóng cả 2 cánh, Dừng, Mở cánh 1, Đóng cánh 1 | — | sheet: chạm mở sheet riêng (refSelectGate.show) | sheet: chạm mở sheet riêng (refSelectGate.show) |
| `gatesh` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatev2` | LLM (không có hành động 'bật' (có: app dựng theo cấu hì) |  | — | missing: vòng nhãn không có 'bật' (không đổi) | missing: vòng nhãn không có 'bật' (không đổi) |
| `gateway` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatewayv2` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatewayv2_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatewayv3` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `gatewayv4` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `hsrf` | LLM (không có hành động 'bật' (có: Bật chuông, Tắt chuô) | Bật chuông, Tắt chuông | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `hsrfv2` | LLM (không có hành động 'bật' (có: Bật chuông, Tắt chuô) | Bật chuông, Tắt chuông | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `hubslock` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `iogateway` | LLM (form có mục Chọn đầu ra (bộ đa năng) chưa có bộ th) | Bật, Tắt | mqtt-action | screen: chạm mở màn riêng (màn KEY_SELECT_IO_GATEWAY_COLLECTION_SCRE | screen: chạm mở màn riêng (màn KEY_SELECT_IO_GATEWAY_COLLECTION_SCRE |
| `irchild` | LLM (form hẹn giờ dạng ir_remote) |  | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | screen: chạm mở màn riêng (màn tvScreen) |
| `irchildv2` | LLM (form hẹn giờ dạng ir_remote) |  | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | screen: chạm mở màn riêng (màn tvScreen) |
| `irchildv3` | LLM (form hẹn giờ dạng ir_remote) |  | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | screen: chạm mở màn riêng (màn tvScreen) |
| `irchildv4` | LLM (form hẹn giờ dạng ir_remote) |  | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | screen: chạm mở màn riêng (màn tvScreen) |
| `irwifi` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `irwifiv2` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `irwifiv3` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (setIsVisibleModalAC) | sheet: chạm mở sheet riêng (setIsVisibleModalAC) |
| `irwifiv4` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (setIsVisibleModalACTempHumi) | sheet: chạm mở sheet riêng (setIsVisibleModalACTempHumi) |
| `lhrtcsw` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `lhswitch` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `lhswitch2v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `lhswitch3v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `nswitch` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `ocswifi` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Mở cửa → Quá thời gian đóng cửa →  | missing: vòng nhãn không có 'bật' (Mở cửa → Quá thời gian đóng cửa →  |
| `radar_wc` | LLM (form hẹn giờ dạng rada_wc) |  | mqtt-action | screen: chạm mở màn riêng (màn KEY_RADA_WC_CONTROL_BUTTON) | screen: chạm mở màn riêng (màn KEY_RADA_WC_CONTROL_BUTTON) |
| `radav1` | LLM (không có hành động 'bật' (có: Bật/Tắt theo c.biến,) | Bật/Tắt theo c.biến, Không Bật/Tắt theo c.biến | mqtt-action | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `radav2` | LLM (không có hành động 'bật' (có: Bật/Tắt theo c.biến,) | Bật/Tắt theo c.biến, Không Bật/Tắt theo c.biến | mqtt-action | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `radav3` | Test ID | Bật, Tắt | mqtt-action | 1 chạm | 1 chạm |
| `radav4` | Test ID | Bật, Tắt | mqtt-action | 1 chạm | 1 chạm |
| `radav5` | Test ID | Bật, Tắt | mqtt-action | 1 chạm | 1 chạm |
| `rfbtn` | Test ID | Bật, Tắt | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `rfchild` | LLM (form hẹn giờ dạng ir_remote) |  | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | screen: chạm mở màn riêng (màn tvScreen) |
| `rfdb` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Có chuông → Không chọn) | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `rfdbv2` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Có chuông → Không chọn) | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `rfmos` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Phát hiện chuyển động → Không chọn | missing: vòng nhãn không có 'bật' (Phát hiện chuyển động → Không chọn |
| `rfocs` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Cửa mở  → Đóng cửa → Không chọn) | missing: vòng nhãn không có 'bật' (Cửa mở  → Đóng cửa → Không chọn) |
| `rfrm` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Nút ấn 1 → Nút ấn 2 → Nút ấn 3 → N | missing: vòng nhãn không có 'bật' (Nút ấn 1 → Nút ấn 2 → Nút ấn 3 → N |
| `rfsms` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k | missing: vòng nhãn không có 'bật' (Phát hiện khói → Không phát hiện k |
| `rfsos` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Cảnh báo → Không chọn) | missing: vòng nhãn không có 'bật' (Cảnh báo → Không chọn) |
| `scenario_sw6` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | — | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `sdoor` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor10` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor11` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor12` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor13` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor14` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor2` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor2_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sdoor3` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor3_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sdoor4` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor5` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor5_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sdoor6` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor7` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor8` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor9` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sdoor_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sdoorbox` | LLM (không có hành động 'bật' (có: Khoá cửa, Mở khoá cử) | Khoá cửa, Mở khoá cửa, Mở cửa | — | sheet: chạm mở sheet riêng (refSelectDoor.show) | sheet: chạm mở sheet riêng (refSelectDoor.show) |
| `sfhubrf` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sfhubrfmcu` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sfhubrfpro` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sk02wifi` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `skemeter` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (refSelectElMeter.show) | sheet: chạm mở sheet riêng (refSelectElMeter.show) |
| `slock` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Mở khoá → Khoá → Không chọn) | missing: vòng nhãn không có 'bật' (Mở khoá → Khoá → Không chọn) |
| `slock_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `sswitch` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `sswitch2v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `stair_sensor` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) | sheet: chạm mở sheet riêng (setIsVisibleModalSensor) |
| `stairled` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `stairled2l` | LLM (không có hành động 'bật' (có: Bật cảm biến, Tắt cả) | Bật cảm biến, Tắt cảm biến | mqtt-action | sheet: chạm mở sheet riêng (refSelectStairLed) | sheet: chạm mở sheet riêng (refSelectStairLed) |
| `swble_v2` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `swcurtain` | LLM (form hẹn giờ dạng blind_slider) |  | — | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c | missing: vòng nhãn không có 'bật' (Rèm mở → Rèm đóng → Dừng → Không c |
| `swinput` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwinput.show) | 1 chạm |
| `swinputv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwinput.show) | 1 chạm |
| `swled` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `swledv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `swmini` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `swminiv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `swshock` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwshock.show) | 1 chạm |
| `swshock_hun` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwshock.show) | 1 chạm |
| `swshockv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwshock.show) | 1 chạm |
| `swshohuv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | sheet: chạm mở sheet riêng (refSelectSwshock.show) | 1 chạm |
| `swsim` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `swsimv2` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-actions | 1 chạm | 1 chạm |
| `swsimv3` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-actions | 1 chạm | 1 chạm |
| `swstair` | theo nhãn | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em, Bật liên kết cảm biến | mqtt-action | 1 chạm | 1 chạm |
| `swstair_ble` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `swstair_ble_lk` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `tadohub` | Test ID | Bật, Tắt | — | 1 chạm | 1 chạm |
| `tadolock` | Test ID | Bật, Tắt | — | missing: vòng nhãn không có 'bật' (Mở khoá → Khoá → Không chọn) | missing: vòng nhãn không có 'bật' (Mở khoá → Khoá → Không chọn) |
| `thief` | LLM (form hẹn giờ dạng thief) |  | mqtt-action | sheet: chạm mở sheet riêng (refSelectThief.show) | sheet: nhãn không đổi khi chạm: có thể mở sheet riêng |
| `thswifi` | Test ID | Bật, Tắt | — | sheet: chạm mở sheet riêng (ModalSelectOptionThsSensorRef) | sheet: chạm mở sheet riêng (ModalSelectOptionThsSensorRef) |
| `wsdatic` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wsdatic3v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wsgate` | LLM (không có hành động 'bật' (có: app dựng theo cấu hì) |  | — | missing: vòng nhãn không có 'bật' (không đổi) | missing: vòng nhãn không có 'bật' (không đổi) |
| `wsm` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wswc` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wswitch` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wswitch2v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
| `wswitch3v` | Test ID | Bật, Tắt, Khoá trẻ em, Mở khoá trẻ em | mqtt-action | 1 chạm | 1 chạm |
