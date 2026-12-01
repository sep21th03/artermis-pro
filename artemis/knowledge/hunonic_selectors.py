"""Android test IDs used by Hunonic workflows."""

from artemis.knowledge.models import Workflow


SELECTORS = {
    "auth.login_password": "auth-login-phone, auth-login-password, auth-login-submit",
    "auth.switch_account": "auth-saved-accounts, auth-login-submit",
    "auth.logout": "home-menu-tab, menu-logout, auth-logout-dialog-confirm",
    "auth.forgot_password": "auth-forgot-password, auth-recovery-submit",
    "auth.register": "auth-register, auth-register-verify-account, auth-register-submit",
    "auth.current_account": "home-menu-tab",
    "home.current_house": "home-tab",
    "home.switch_house": "menu-manage-houses, house-select-<id>, home-tab",
    "home.create_house": "house-form-name, house-form-address, house-form-save",
    "home.edit_house": "house-actions-<id>, house-action-edit, house-form-name, house-form-save",
    "home.set_default_house": "house-actions-<id>, house-action-set-default",
    "home.share_house": "house-actions-<id>, house-action-share",
    "home.delete_house": "house-actions-<id>, house-action-delete",
    "navigation.open_home": "home-tab",
    "navigation.open_rooms": "rooms-tab",
    "navigation.open_collections": "scenes-tab",
    "navigation.open_menu": "home-menu-tab",
    "navigation.open_house_management": "menu-manage-houses, house-management-header",
    "navigation.open_device_share_manager": "menu-manage-shared-devices, shared-devices-header",
    "navigation.open_notifications": "menu-notifications, notifications-header",
    "navigation.open_account_profile": "home-menu-tab, account-profile",
    "notification.view_center": "home-menu-tab, menu-notifications, notifications-header",
    "device.view_all": "rooms-all-devices",
    "navigation.open_all_devices": "rooms-all-devices",
    "device.card_tap_vs_hold": "device-card-<id>",
    "device.toggle_power": "device-card-<id>",
    "device.share_multiple": "menu-share-multiple-devices",
    "room.create_room": "rooms-add, room-create-save",
    "room.edit_room": "room-edit-save",
    "room.sort_rooms": "rooms-sort",
    "scene.create_press": (
        "scenes-tab, scene-create, scene-create-press-custom, scene-name, scene-add-action, "
        "scene-action-device, device-picker-item-<id>, device-picker-done, scene-save, scene-open-<id>"
    ),
    "scene.run_press": "scenes-tab, scene-run-<id>",
    "scene.sort_press": "scenes-tab, scene-sort, scene-sort-save",
    "timer.create_device_timer": "device-timers, alarm-add, alarm-time, alarm-action, alarm-storage, alarm-save",
    "timer.edit_device_timer": "device-timers, alarm-row-<id>, alarm-time, alarm-action, alarm-storage, alarm-save",
    "timer.delete_device_timer": "device-timers, alarm-row-<id>, alarm-delete, alarm-delete-dialog-confirm",
    "navigation.open_device_timers": "device-timers",
    "navigation.open_timer_editor": "alarm-add, alarm-row-<id>",

    # Authentication and account state.
    "auth.current_account": "home-menu-tab, account-current",

    # Device management. Dynamic records always retain the database id so
    # duplicate display names can be rejected by the deterministic runner.
    "device.add_device": "home-menu-tab, menu-add-device, device-add-qr, device-add-ble",
    "device.delete": "device-card-<id>, device-settings, device-delete, device-delete-dialog-confirm",
    "device.manage_shares": "home-menu-tab, menu-manage-shared-devices, shared-devices-header",
    "device.move_house": "device-card-<id>, device-settings, device-move-house, house-select-<id>",
    "device.rename": "device-card-<id>, device-settings, device-name, device-save",
    "device.share_one": "device-card-<id>, device-share, device-share-account, device-share-submit",

    # All device-action workflows use the same selection surface. Every
    # shared ActionSheet/BottomSheet option also gets a stable index fallback
    # in the app, even when a legacy caller did not supply a semantic id.
    "device_action.selector": "device-picker-item-<id>, device-picker-done",
    "device_action.switch": "device-picker-item-<id>, device-picker-done",
    "device_action.sdoor": "device-picker-item-<id>, bottom-sheet-option-<index>, device-picker-done",
    "device_action.bottomsheet.sdoor": "device-picker-item-<id>, bottom-sheet-option-<index>, device-picker-done",
    "device_action.neo_r6": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.bottomsheet.neo_r6": "device-picker-item-<id>, bottom-sheet-option-<index>, device-picker-done",
    "device_action.gate": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.gate_hun": "device-picker-item-<id>, bottom-sheet-option-<index>, device-picker-done",
    "device_action.blind": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.fan": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.smart_lock": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.ocs_wifi": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.rf_remote": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.rf_button_collection": "device-picker-item-<id>, bottom-sheet-option-<index>, device-picker-done",
    "device_action.rf_event": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.ir_rf_child": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.buoy_thief_shock": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.doorbell_hsrf": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.camera": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.driver_led_dali": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.io_gateway": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.led_ht": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.stair_led": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.meter_atm": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.motion_rada_sensor": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",
    "device_action.ths_sensor": "device-picker-item-<id>, action-sheet-option-<index>, device-picker-done",

    # House management and invitations.
    "home.respond_share_invitation": "house-invitation-<id>, house-invitation-accept, house-invitation-reject",
    "home.switch_house_modal": "house-switch-dialog, house-switch-dialog-confirm, house-switch-dialog-cancel",

    # Remaining navigation destinations.
    "navigation.bottom_tabs_overview": "home-tab, rooms-tab, scenes-tab, home-menu-tab",
    "navigation.open_change_wifi": "device-card-<id>, device-settings, device-change-wifi",
    "navigation.open_device_history": "device-card-<id>, device-history",
    "navigation.open_device_settings": "device-card-<id>, device-settings",
    "navigation.open_device_share": "device-card-<id>, device-share",
    "navigation.open_display_settings": "home-menu-tab, menu-display-settings, display-settings-header",
    "navigation.open_firmware_updates": "home-menu-tab, menu-firmware-updates, firmware-updates-header",
    "navigation.open_language_settings": "home-menu-tab, menu-language-settings, language-settings-header",
    "navigation.open_qr_device_scanner": "home-menu-tab, menu-add-device, device-add-qr",
    "navigation.open_scene_editor": "scenes-tab, scene-open-<id>, scene-edit",

    # Rooms.
    "room.delete_room": "rooms-tab, room-actions-<id>, room-delete, room-delete-dialog-confirm",
    "room.toggle_all_devices": "rooms-tab, room-open-<id>, room-toggle-all",

    # Scene variants share the same editor primitives.
    "scene.create_automation": "scenes-tab, scene-create, scene-create-automation, scene-name, scene-add-condition, scene-add-action, scene-save",
    "scene.create_scheduled": "scenes-tab, scene-create, scene-create-scheduled, scene-name, scene-schedule, scene-add-action, scene-save",
    "scene.delete": "scenes-tab, scene-open-<id>, scene-delete, scene-delete-dialog-confirm",

    # Settings.
    "settings.change_language": "auth-language, language-option-<code>",
    "settings.change_theme": "home-menu-tab, menu-display-settings, theme-option-light, theme-option-dark",
    "settings.change_wifi": "device-card-<id>, device-settings, device-change-wifi, wifi-ssid, wifi-password, wifi-submit",

    # Timer state controls.
    "timer.toggle_active": "device-timers, alarm-row-<id>, alarm-active-toggle",
    "timer.toggle_all": "device-timers, alarm-toggle-all",
}


def selector_hint(workflow: Workflow) -> str:
    selectors = SELECTORS.get(workflow.id) if workflow.app_id == "hunonic" else None
    if not selectors:
        return ""
    hint = f"  Test ID Android (khi có trên UI): {selectors}"
    if "<id>" in selectors:
        hint += " · <id> là ID bản ghi, đối chiếu đúng tên trên UI."
    return hint
