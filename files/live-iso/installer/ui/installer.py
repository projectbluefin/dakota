#!/usr/bin/env python3

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GObject, Gio, GLib
import dbus
import dbus.mainloop.glib
import subprocess
import sys
import os
import gettext
import locale

import qr
import strength

gettext.install('org.projectbluefin.Installer')
locale.textdomain('org.projectbluefin.Installer')


gresource = Gio.Resource.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'org.projectbluefin.Installer.gresource'))
Gio.Resource._register(gresource)


# The rows of "Unlock at Startup", in the order of disk-selector.ui.
UNLOCK_CHOICES = ('tpm', 'passphrase')
# What the strength bar says under a passphrase the policy allows, by its
# level (strength.py).
STRENGTH_WORDS = {2: _("Weak"), 3: _("Strong"), 4: _("Strong"), 5: _("Excellent")}


def human_readable_size(size):
    for suffix in ["B", "KB", "MB", "GB", "TB"]:
        if size < 10 and suffix != "B":
            return f"{size:.1f}{suffix}"
        if size < 1024 or suffix == "TB":
            r = round(size)
            return f"{r}{suffix}"
        size /= 1024


BUS = 'org.gnome.Installer1'
# Long enough to read where the install goes next.
HAND_OVER_AFTER_SECONDS = 7
# The cover is up this long before the screen is handed over: enough for it
# to be drawn. It is taken down again if the live session is still there
# after COVER_GIVE_UP_SECONDS, so a failed hand-over does not hide the
# installer for good.
COVER_LEAD_MS = 600
COVER_GIVE_UP_SECONDS = 60
# The cover's background is the colour GNOME Shell starts a session with,
# so the cover and the starting account setup read as one screen. The QR
# code keeps its white tile in the dark style too: a scanner needs it.
CSS = b"""
window.handover-cover { background: #282828; color: white; }
window.handover-cover .cover-title { font-size: 26px; font-weight: 700; }
window.handover-cover .cover-detail { font-size: 15px; opacity: 0.7; }
.recovery-card { padding: 12px 18px 12px 12px; }
.recovery-card.no-code { padding-left: 18px; }
.recovery-key { font-size: 1.2em; letter-spacing: 0.04em; line-height: 1.5; }
.qr-tile { border-radius: 9px; }
levelbar .strength-weak { background-color: @destructive_bg_color; }
levelbar .strength-low { background-color: @warning_bg_color; }
levelbar .strength-medium, levelbar .strength-good, levelbar .strength-high { background-color: @success_bg_color; }
"""
# The transient unit the daemon runs `flatpak preinstall` in, and where its
# outcome is left once systemd has forgotten the unit (daemon.py).
APPS_UNIT = 'dakota-flatpak-preinstall.service'
APPS_RESULT = '/run/dakota-installer/apps-result'


def apps_state():
    """Where the image's Flatpaks are: installing, done, failed or none.

    Asked of systemd and not of the daemon, which stops when the user
    closes the finished installer while the Flatpaks are still coming in.
    """
    r = subprocess.run(['systemctl', 'show', APPS_UNIT, '--property=LoadState', '--value'],
                       capture_output=True, text=True)
    if r.stdout.strip() == 'loaded':
        return 'installing'
    try:
        with open(APPS_RESULT) as f:
            result = f.read().strip()
    except OSError:
        return 'none'
    return 'done' if result == 'success' else 'failed'


def error_text(error):
    """What a failed call to the daemon says, without the D-Bus error name."""
    return error.get_dbus_message() or str(error)


class Installer:
    """The install daemon, which does everything that needs privileges."""

    def __init__(self, on_finished, on_error, on_stopped):
        self._on_finished = on_finished
        self._on_error = on_error
        self.system_bus = dbus.SystemBus()
        # The daemon is restarted if it fails, and comes back under a new
        # bus address; follow the name.
        obj = self.system_bus.get_object(BUS, '/org/gnome/Installer', follow_name_owner_changes=True)
        self._installer = dbus.Interface(obj, dbus_interface=BUS)
        self._installer.connect_to_signal('InstallationFinished', self._installation_finished)
        self._installer.connect_to_signal('InstallationFailed', self._installation_failed)
        self._installer.connect_to_signal('Progress', self._progress)
        self.system_bus.watch_name_owner(BUS, lambda owner: owner or on_stopped())
        self.on_progress = None
        self.encrypt = True
        self.secure_boot = True
        # How an encrypted disk opens at startup: 'tpm' or 'passphrase'.
        self.unlock = 'tpm'
        self.passphrase = ''

    def encryption_blocker(self):
        return str(self._installer.GetEncryptionBlocker())

    def disks(self):
        return [(str(name), str(ident), str(model), str(transport), int(size), bool(has_data), str(problem))
                for name, ident, model, transport, size, has_data, problem in self._installer.GetDisks()]

    def install(self, name, ident, home_name='', home_ident=''):
        options = {'encrypt': dbus.Boolean(self.encrypt),
                   'secure-boot': dbus.Boolean(self.secure_boot)}
        if self.encrypt:
            options['unlock'] = dbus.String(self.unlock)
            if self.unlock == 'passphrase':
                options['passphrase'] = dbus.String(self.passphrase)
        if home_name:
            options['home-device'] = dbus.String(home_name)
            options['home-ident'] = dbus.String(home_ident)
        self._installer.Install(name, ident, dbus.Dictionary(options, signature='sv'))

    def home_key(self):
        return str(self._installer.GetHomeKey())

    def unlock_of_install(self):
        """How the installed disk opens at startup, or '' when it is not encrypted."""
        return str(self._installer.GetUnlock())

    def secure_boot_state(self):
        enabled, enrolled = self._installer.GetSecureBootState()
        return bool(enabled), bool(enrolled)

    def restart(self):
        self._installer.Restart()

    def status(self):
        state, step, fraction, key, mok, message = self._installer.GetStatus()
        return str(state), str(step), float(fraction), str(key), bool(mok), str(message)

    def hand_over(self):
        self._installer.HandOver()

    def acknowledge(self):
        self._installer.Acknowledge()

    def _progress(self, step, fraction):
        if self.on_progress:
            self.on_progress(str(step), float(fraction))

    def _installation_finished(self):
        self._on_finished()

    def _installation_failed(self, message, can_retry):
        self._on_error(str(message), bool(can_retry))


@Gtk.Template(resource_path="/org/projectbluefin/Installer/erase-disk.ui")
class EraseDiskAlertDialog(Adw.AlertDialog):
    """Asked before every install, with the disk named: it is about to be erased."""
    __gtype_name__ = "EraseDiskAlertDialog"

    def onResponse(self, source, result):
        if self.choose_finish(result) == "erase":
            self._app.start_install(self._row, self._home_row)

    def __init__(self, parent, app, row, home_row=None):
        super().__init__()
        self._app = app
        self._row = row
        self._home_row = home_row
        if home_row is not None:
            self.set_heading(_("Erase Both Disks?"))
            body = _("Installing Bluefin erases everything on {root} and {home}.").format(
                root=row.describe(), home=home_row.describe())
            if row.has_data() or home_row.has_data():
                body = _("One or both disks contain data.") + " " + body
        else:
            body = _("Installing Bluefin erases everything on {disk}.").format(disk=row.describe())
            if row.has_data():
                body = _("This disk contains data.") + " " + body
        if not app.installer.encrypt:
            body += " " + _("The new system will not be encrypted.")
        self.set_body(body)
        self.choose(parent, None, self.onResponse)


@Gtk.Template(resource_path="/org/projectbluefin/Installer/install-button.ui")
class InstallButton(Gtk.Button):
    __gtype_name__ = "InstallButton"

    @Gtk.Template.Callback()
    def doInstall(self, *args):
        root_row = self._selector.DiskList.get_selected_row()
        home_row = None
        if self._selector.SeparateHomeRow.get_active():
            home_row = self._selector.HomeDiskList.get_selected_row()
        EraseDiskAlertDialog(self, self._app, root_row, home_row)

    def __init__(self, app, selector):
        super().__init__()
        self._app = app
        self._selector = selector

@Gtk.Template(resource_path="/org/projectbluefin/Installer/install-or-live.ui")
class InstallOrLive(Adw.NavigationPage):
    __gtype_name__ = "InstallOrLive"

    StatusPage = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def clicked_install(self, *args):
        self._on_install()

    @Gtk.Template.Callback()
    def clicked_try(self, *args):
        self._on_try()

    def __init__(self, on_try, on_install):
        super().__init__()
        self._on_try = on_try
        self._on_install = on_install

@Gtk.Template(resource_path="/org/projectbluefin/Installer/disk-selector.ui")
class DiskSelector(Adw.NavigationPage):
    __gtype_name__ = "DiskSelector"

    DiskList = Gtk.Template.Child()
    HomeGroup = Gtk.Template.Child()
    SeparateHomeRow = Gtk.Template.Child()
    HomeDiskList = Gtk.Template.Child()
    EncryptionRow = Gtk.Template.Child()
    UnlockRow = Gtk.Template.Child()
    PassphraseRow = Gtk.Template.Child()
    StrengthRow = Gtk.Template.Child()
    StrengthBar = Gtk.Template.Child()
    StrengthHint = Gtk.Template.Child()
    ConfirmRow = Gtk.Template.Child()
    SecureBootRow = Gtk.Template.Child()

@Gtk.Template(resource_path="/org/projectbluefin/Installer/status-display.ui")
class StatusDisplay(Adw.NavigationPage):
    __gtype_name__ = "StatusDisplay"

    StatusPage = Gtk.Template.Child()
    ProgressBox = Gtk.Template.Child()
    Progress = Gtk.Template.Child()
    StepLabel = Gtk.Template.Child()
    RecoveryKey = Gtk.Template.Child()
    RecoveryKeyTitle = Gtk.Template.Child()
    RecoveryKeyDisplay = Gtk.Template.Child()
    RecoveryKeyHelp = Gtk.Template.Child()
    RecoveryQR = Gtk.Template.Child()
    CopyKey = Gtk.Template.Child()
    HomeRecoveryKey = Gtk.Template.Child()
    HomeRecoveryKeyTitle = Gtk.Template.Child()
    HomeRecoveryKeyDisplay = Gtk.Template.Child()
    HomeRecoveryKeyHelp = Gtk.Template.Child()
    HomeRecoveryQR = Gtk.Template.Child()
    CopyHomeKey = Gtk.Template.Child()
    Notes = Gtk.Template.Child()
    SecureBootNoteRow = Gtk.Template.Child()
    FirmwareRow = Gtk.Template.Child()
    AppsRow = Gtk.Template.Child()
    AppsSpinner = Gtk.Template.Child()
    AppsIcon = Gtk.Template.Child()
    FinishBar = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def clicked_keep(self, *args):
        try:
            self._app.installer.acknowledge()
        except dbus.DBusException as error:
            self._app.alert(_("The Installer Did Not Answer"), error_text(error))
            return
        self._app.close_finished()

    @Gtk.Template.Callback()
    def clicked_restart(self, *args):
        try:
            self._app.installer.restart()
        except dbus.DBusException as error:
            self._app.alert(_("The Installer Did Not Answer"), error_text(error))

    @Gtk.Template.Callback()
    def clicked_copy_key(self, *args):
        self.get_clipboard().set(self.key)
        self.CopyKey.set_icon_name("object-select-symbolic")
        self.CopyKey.set_tooltip_text(_("Copied"))
        GLib.timeout_add_seconds(2, self._reset_copy_key)

    @Gtk.Template.Callback()
    def clicked_copy_home_key(self, *args):
        self.get_clipboard().set(self.home_key)
        self.CopyHomeKey.set_icon_name("object-select-symbolic")
        self.CopyHomeKey.set_tooltip_text(_("Copied"))
        GLib.timeout_add_seconds(2, self._reset_copy_home_key)

    def _reset_copy_key(self):
        self.CopyKey.set_icon_name("edit-copy-symbolic")
        self.CopyKey.set_tooltip_text(_("Copy"))
        return False

    def _reset_copy_home_key(self):
        self.CopyHomeKey.set_icon_name("edit-copy-symbolic")
        self.CopyHomeKey.set_tooltip_text(_("Copy"))
        return False

    @staticmethod
    def _format_key(key):
        groups = key.split('-')
        half = len(groups) // 2
        return ('-'.join(groups[:half]) + '-\n' + '-'.join(groups[half:])
                if half else key)

    def show_key(self, key):
        """The key as two lines of four groups: short enough to read back
        while writing it down. Copy gives it whole."""
        self.key = key
        self.RecoveryKey.set_label(self._format_key(key))

    def show_home_key(self, key):
        self.home_key = key
        self.HomeRecoveryKey.set_label(self._format_key(key))

    def __init__(self, app):
        super().__init__()
        self._app = app
        self.key = ''
        self.home_key = ''

class Cover(Gtk.Window):
    """What is on screen while the live session hands over to account setup.

    The account setup session shows an empty screen for its first seconds.
    The cover says what is happening before that, in the same colour, so
    the switch does not look like the session crashed.
    """

    def __init__(self, app):
        super().__init__(application=app, decorated=False)
        self.add_css_class('handover-cover')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        spinner = Adw.Spinner()
        spinner.set_size_request(48, 48)
        title = Gtk.Label(label=_("Starting account setup"))
        title.add_css_class('cover-title')
        detail = Gtk.Label(label=_("Bluefin keeps installing in the background."))
        detail.add_css_class('cover-detail')
        for widget in (spinner, title, detail):
            box.append(widget)
        self.set_child(box)
        self.fullscreen()


@Gtk.Template(resource_path="/org/projectbluefin/Installer/installer-window.ui")
class InstallerWindow(Adw.ApplicationWindow):
    __gtype_name__ = "InstallerWindow"

    Header = Gtk.Template.Child()
    ToolbarView = Gtk.Template.Child()
    NavigationView = Gtk.Template.Child()

@Gtk.Template(resource_path="/org/projectbluefin/Installer/disk-row.ui")
class DiskRow(Adw.ActionRow):
    __gtype_name__ = "DiskRow"

    def __init__(self, name, ident, model, transport, size, has_data, problem):
        super().__init__()
        self._name = name
        self._ident = ident
        self._model = model or _("Disk")
        self._size = size
        self._has_data = has_data
        self.set_title(self._model)
        self.set_subtitle(f"{human_readable_size(size)} · {name}")
        if problem:
            self.set_selectable(False)
            self.add_suffix(ErrorIcon(GLib.markup_escape_text(problem)))
        elif has_data:
            self.add_suffix(WarningIcon(_("<b>This disk contains data.</b>")))
        icon = 'drive-harddisk-usb-symbolic' if transport == 'usb' else 'drive-harddisk-symbolic'
        self.add_prefix(Gtk.Image.new_from_icon_name(icon))

    def get_device_name(self):
        return self._name

    def get_ident(self):
        return self._ident

    def has_data(self):
        return self._has_data

    def describe(self):
        return f"{self._model} ({human_readable_size(self._size)}, {self._name})"

@Gtk.Template(resource_path="/org/projectbluefin/Installer/warning-icon.ui")
class WarningIcon(Gtk.Box):
    __gtype_name__ = "WarningIcon"

    WarningLabel = Gtk.Template.Child()

    def __init__(self, text):
        super().__init__()
        self.WarningLabel.set_markup(text)


@Gtk.Template(resource_path="/org/projectbluefin/Installer/error-icon.ui")
class ErrorIcon(Gtk.Box):
    __gtype_name__ = "ErrorIcon"

    ErrorLabel = Gtk.Template.Child()

    def __init__(self, text):
        super().__init__()
        self.ErrorLabel.set_markup(text)


class InstallerApp(Adw.Application):
    def __init__(self, mainloop, **kwargs):
        super().__init__(**kwargs)
        self.connect('activate', self.on_activate)
        self.install_action = Gio.SimpleAction.new('install', None)
        self.install_action.connect('activate', self.on_activate_installer)
        self.add_action(self.install_action)
        self.mainloop = mainloop
        self._status_content = None
        self._handed_over = True
        self._done = False
        self._cover = None
        self._apps = None           # the last apps_state() shown
        self._apps_watched = False
        self._window_closed = False

    def _on_finished(self):
        self._done = True
        state, step, fraction, key, mok_queued, warning = self.installer.status()
        page = self._status_content
        page.ProgressBox.set_visible(False)
        # No icon: the page has the key to show, and with a large tick above
        # it the notes below would not fit the window.
        page.StatusPage.set_icon_name(None)
        page.StatusPage.set_title(_("Bluefin Is Installed"))
        page.StatusPage.set_description(_("You are running from your disk now. You can remove the install media."))
        # No key: the disk is not encrypted.
        page.RecoveryKeyDisplay.set_visible(bool(key))
        home_key = self.installer.home_key() if key else ''
        page.HomeRecoveryKeyDisplay.set_visible(bool(home_key))
        if key:
            page.RecoveryKeyTitle.set_label(
                _("System Disk Recovery Key") if home_key else _("Recovery Key"))
            page.show_key(key)
            with_code = self._show_qr(page, key)
        if home_key:
            page.show_home_key(home_key)
            home_with_code = self._show_qr(page, home_key, home=True)
            page.HomeRecoveryKeyHelp.set_label(
                _("It unlocks your personal files disk on its own if needed. "
                  "Scan the code with a phone, or write the key down.")
                if home_with_code else
                _("It unlocks your personal files disk on its own if needed. "
                  "Write it down and keep it somewhere safe."))
        if mok_queued:
            page.SecureBootNoteRow.set_subtitle(_("On the next restart choose \"Enroll MOK\", then Continue, then Yes, and enter the password: dakota"))
            page.SecureBootNoteRow.set_visible(True)
        elif warning:
            page.SecureBootNoteRow.set_title(_("Secure Boot Is Not Set Up"))
            page.SecureBootNoteRow.set_subtitle(warning)
            page.SecureBootNoteRow.set_visible(True)
        # Only a disk that unlocks by itself can stop doing so.
        by_passphrase = bool(key) and self.installer.unlock_of_install() == 'passphrase'
        page.FirmwareRow.set_visible(bool(key) and not by_passphrase)
        if key:
            page.RecoveryKeyHelp.set_label(self._key_help(by_passphrase, with_code))
        page.Notes.set_visible(page.SecureBootNoteRow.get_visible() or bool(key))
        page.FinishBar.set_reveal_bottom_bars(True)
        self._watch_apps()

    def _show_qr(self, page, key, home=False):
        """The key again as a QR code, to save it with a phone.

        The clipboard does not outlive the restart, and the key is long to
        copy by hand. Returns whether the code could be drawn.
        """
        display = page.HomeRecoveryKeyDisplay if home else page.RecoveryKeyDisplay
        picture = page.HomeRecoveryQR if home else page.RecoveryQR
        try:
            side, data = qr.pixels(qr.modules(key), scale=4)
        except qr.Unavailable as error:
            print(f'no QR code: {error}', file=sys.stderr)
            display.add_css_class('no-code')
            return False
        texture = Gdk.MemoryTexture.new(side, side, Gdk.MemoryFormat.R8G8B8,
                                        GLib.Bytes.new(data), side * 3)
        picture.set_paintable(texture)
        picture.set_visible(True)
        return True

    @staticmethod
    def _key_help(by_passphrase, with_code):
        """What the recovery key is for, and how to keep it."""
        if by_passphrase:
            what = _("It unlocks your disk if you forget your passphrase.")
        else:
            what = _("It unlocks your disk if the security chip cannot.")
        if with_code:
            keep = _("Scan the code with a phone, or write the key down.")
        else:
            keep = _("Write it down and keep it somewhere safe.")
        return what + " " + keep

    def _watch_apps(self):
        """Say when the image's Flatpaks are being installed, and when they are in.

        Until then the dock has no browser and no app store, and nothing
        else tells the user why. The final page says it while it is open.
        Once it is closed, notifications do.
        """
        # Every window that shows the final page, not only the first one.
        self.win.connect('close-request', self._on_close_request)
        if self._apps_watched:
            # Still watching from before. The page is new: say what is known.
            self._show_apps(self._apps)
            return
        self._apps_watched = True
        if self._update_apps():
            GLib.timeout_add_seconds(3, self._update_apps)

    def _update_apps(self):
        state = apps_state()
        if state != self._apps:
            self._apps = state
            if self._window_closed:
                self._notify_apps(state)
            else:
                self._show_apps(state)
        if state == 'installing':
            return True
        if self._window_closed:
            self.release()
        return False

    @staticmethod
    def _apps_text(state):
        return {
            'installing': (_("Your Apps Are Being Installed"),
                           _("Your browser and the app store appear when this finishes. Restarting now is safe.")),
            'done': (_("Your Apps Are Ready"),
                     _("Everything Bluefin comes with is installed.")),
            'failed': (_("Some Apps Could Not Be Installed"),
                       _("Bluefin tries again the next time it starts with a network connection.")),
        }.get(state)

    def _show_apps(self, state):
        text = self._apps_text(state)
        if text is None:
            return
        page = self._status_content
        page.AppsRow.set_title(text[0])
        page.AppsRow.set_subtitle(text[1])
        page.AppsSpinner.set_visible(state == 'installing')
        page.AppsIcon.set_from_icon_name(
            'object-select-symbolic' if state == 'done' else 'dialog-warning-symbolic')
        page.AppsIcon.set_visible(state != 'installing')
        page.AppsRow.set_visible(True)
        page.Notes.set_visible(True)

    def _notify_apps(self, state):
        text = self._apps_text(state)
        if text is None:
            return
        notification = Gio.Notification.new(text[0])
        notification.set_body(text[1])
        self.send_notification('apps', notification)

    def _leave_window(self):
        """The final page is going away while the Flatpaks are still coming
        in: stay around without a window, and say the rest in notifications."""
        self.hold()
        self._window_closed = True
        self._notify_apps('installing')

    def _on_close_request(self, window):
        if self._apps == 'installing' and not self._window_closed:
            self._leave_window()
        return False

    def close_finished(self):
        """Close the finished installer ("Keep Using Bluefin")."""
        if self._apps != 'installing':
            self.quit()
            return
        self._leave_window()
        self.win.destroy()

    def _on_error(self, message, can_retry=False):
        if can_retry:
            # Nothing was moved: back to the disk list, with the reason.
            self.win.NavigationView.pop_to_page(self._disk_selector)
            self._status_content = None
            self.win.Header.pack_end(self._install_button)
            self._load_disks()
            self.alert(_("Installation Could Not Start"), message)
            return
        self._done = True
        page = self._status_content
        page.ProgressBox.set_visible(False)
        page.RecoveryKeyDisplay.set_visible(False)
        page.HomeRecoveryKeyDisplay.set_visible(False)
        page.StatusPage.set_icon_name("computer-fail-symbolic")
        page.StatusPage.set_title(_("Installation Failed"))
        page.StatusPage.set_description(message)

    def _on_stopped(self):
        # The daemon went away. It is restarted and reports what became of
        # the install; show that when it is back.
        if self._status_content is None or self._done:
            return
        GLib.timeout_add_seconds(3, self._after_restart)

    def _after_restart(self):
        try:
            state, step, fraction, key, mok_queued, message = self.installer.status()
        except dbus.DBusException as error:
            state, message = 'failed', error_text(error)
        if state == 'finished':
            self._on_finished()
        elif state != 'installing':
            self._on_error(message or _("The installer stopped unexpectedly."))
        return False

    def alert(self, heading, body):
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("close", _("Close"))
        dialog.present(self.win)

    def _on_progress(self, step, fraction):
        if self._status_content is None:
            return
        self._status_content.Progress.set_fraction(fraction)
        self._status_content.StepLabel.set_label(step)
        self._maybe_hand_over()

    def _maybe_hand_over(self):
        """Hand over to account setup once the session is moving to the disk.

        Not earlier: until then the install can still fail and be tried
        again, and the user has to be here for that.
        """
        if self._handed_over or GLib.get_monotonic_time() < self._hand_over_from:
            return False
        if self.installer.status()[0] != 'installing':
            return False
        self._handed_over = True
        # Kept until now: preparing the disk can fail and be tried again,
        # with the fields still showing what was typed.
        self._forget_passphrase()
        self._cover = Cover(self)
        self._cover.present()
        GLib.timeout_add(COVER_LEAD_MS, self._hand_over)
        GLib.timeout_add_seconds(COVER_GIVE_UP_SECONDS, self._drop_cover)
        return False

    def _forget_passphrase(self):
        """The disk has the passphrase. Nothing here needs it any more."""
        self.installer.passphrase = ''
        selector = getattr(self, '_disk_selector', None)
        if selector is not None:
            selector.PassphraseRow.set_text('')
            selector.ConfirmRow.set_text('')

    def _hand_over(self):
        try:
            self.installer.hand_over()
        except dbus.DBusException as error:
            self._drop_cover()
            self.alert(_("Account Setup Could Not Start"), error_text(error))
        return False

    def _drop_cover(self):
        if self._cover is not None:
            self._cover.destroy()
            self._cover = None
        return False

    def start_install(self, row, home_row=None):
        try:
            if home_row is not None:
                self.installer.install(row.get_device_name(), row.get_ident(),
                                       home_row.get_device_name(), home_row.get_ident())
            else:
                self.installer.install(row.get_device_name(), row.get_ident())
        except dbus.DBusException as error:
            self._load_disks()
            self.alert(_("Installation Could Not Start"), error_text(error))
            return
        self.win.Header.remove(self._install_button)
        self._status_content = StatusDisplay(self)
        self.installer.on_progress = self._on_progress
        page = self._status_content
        page.RecoveryKeyDisplay.set_visible(False)
        page.StatusPage.set_title(_("Installing Bluefin"))
        page.StatusPage.set_description(_("Next, create your account. Bluefin keeps installing in the background."))
        self.win.NavigationView.push(page)
        self._handed_over = False
        self._hand_over_from = GLib.get_monotonic_time() + HAND_OVER_AFTER_SECONDS * 1000000
        GLib.timeout_add_seconds(HAND_OVER_AFTER_SECONDS, self._maybe_hand_over)

    def resume(self, state, step, fraction, message):
        # New account's session: show where the install is.
        self._status_content = StatusDisplay(self)
        self.installer.on_progress = self._on_progress
        page = self._status_content
        page.RecoveryKeyDisplay.set_visible(False)
        page.Progress.set_fraction(fraction)
        page.StepLabel.set_label(step)
        self.win.NavigationView.push(page)
        if state == 'finished':
            self._on_finished()
        elif state == 'failed':
            self._on_error(message)

    def _set_up_encryption(self, page):
        """Encryption, and how the disk opens at startup.

        The choice between the security chip and a passphrase is a row of
        its own, right under the switch: someone who does not want the disk
        to unlock by itself must not have to look for it. A computer
        without a usable chip can still encrypt, with a passphrase.
        """
        encryption, unlock = page.EncryptionRow, page.UnlockRow
        passphrase, confirm = page.PassphraseRow, page.ConfirmRow
        no_chip = bool(self.installer.encryption_blocker())
        if no_chip:
            # Off as before on these computers, and one switch away. There
            # is no choice to offer, so the switch itself says how the disk
            # will open.
            encryption.set_active(False)
            unlock.set_selected(UNLOCK_CHOICES.index('passphrase'))
            encryption.set_subtitle(_("This computer has no usable security chip, so you unlock the disk with a passphrase at every start. You also get a recovery key."))

        def update(*args):
            encrypt = encryption.get_active()
            how = UNLOCK_CHOICES[unlock.get_selected()]
            typed = encrypt and how == 'passphrase'
            unlock.set_visible(encrypt and not no_chip)
            passphrase.set_visible(typed)
            confirm.set_visible(typed)
            if how == 'tpm':
                unlock.set_subtitle(_("This computer's security chip unlocks the disk. Nothing to type."))
            else:
                unlock.set_subtitle(_("You type it every time the computer starts."))
            first, second = passphrase.get_text(), confirm.get_text()
            # The image's password policy judges the passphrase, as it does
            # the account password, and the daemon refuses what it refuses.
            level, reason = strength.level(first) if typed else (0, '')
            weak = typed and level <= strength.REFUSED
            differs = typed and not weak and first != second
            page.StrengthRow.set_visible(typed)
            page.StrengthBar.set_value(level)
            if reason:
                page.StrengthHint.set_label(reason)
            elif level:
                page.StrengthHint.set_label(_("Strength: {word}").format(word=STRENGTH_WORDS[level]))
            else:
                page.StrengthHint.set_label(_("Mix uppercase and lowercase letters, numbers and punctuation."))
            for row, wrong in ((passphrase, weak and bool(first)), (confirm, differs and bool(second))):
                if wrong:
                    row.add_css_class("error")
                else:
                    row.remove_css_class("error")
            confirm.set_title(_("The passphrases differ") if differs and second else _("Confirm Passphrase"))
            self.installer.encrypt = encrypt
            self.installer.unlock = how
            self.installer.passphrase = first if typed else ''
            self._install_button.set_sensitive(not (weak or differs))

        encryption.connect("notify::active", update)
        unlock.connect("notify::selected", update)
        passphrase.connect("changed", update)
        confirm.connect("changed", update)
        update()

    def _load_disks(self):
        """Fill the disk list from the daemon. Without it there is no list."""
        disk_list = self._disk_selector.DiskList
        disk_list.remove_all()
        self._disk_selector.HomeDiskList.remove_all()
        self._available_disks = []
        self._install_button.set_can_target(False)
        try:
            disks = self.installer.disks()
        except dbus.DBusException as error:
            self._disk_selector.HomeGroup.set_visible(False)
            self._disk_selector.SeparateHomeRow.set_active(False)
            self.alert(_("The Disks Could Not Be Read"), error_text(error))
            return
        self._available_disks = disks
        for disk in disks:
            disk_list.append(DiskRow(*disk))
        usable = [d for d in disks if not d[6]]
        self._disk_selector.HomeGroup.set_visible(len(usable) >= 2)
        if len(usable) < 2:
            self._disk_selector.SeparateHomeRow.set_active(False)
        self._refresh_home_disks()
        self._update_install_ready()

    def _refresh_home_disks(self):
        page = self._disk_selector
        home_list = page.HomeDiskList
        previous = home_list.get_selected_row()
        previous_name = previous.get_device_name() if previous is not None else ''
        home_list.remove_all()
        root_row = page.DiskList.get_selected_row()
        root_name = root_row.get_device_name() if root_row is not None else ''
        for disk in getattr(self, '_available_disks', []):
            if disk[0] == root_name:
                continue
            row = DiskRow(*disk)
            home_list.append(row)
            if disk[0] == previous_name and not disk[6]:
                home_list.select_row(row)

    def _update_install_ready(self):
        page = self._disk_selector
        root_row = page.DiskList.get_selected_row()
        want_home = page.SeparateHomeRow.get_active()
        page.HomeDiskList.set_visible(want_home)
        home_row = page.HomeDiskList.get_selected_row() if want_home else None
        ready = root_row is not None and (not want_home or home_row is not None)
        self._install_button.set_can_target(ready)

    def _disk_selected(self, from_list, selected):
        self._refresh_home_disks()
        self._update_install_ready()

    def _home_option_changed(self, *args):
        self._update_install_ready()

    def on_activate(self, app):
        self.install_action.activate(None)

    def on_activate_installer(self, app, parameter):
        if os.getuid() >= 60000:
            # initial setup and greeter sessions never show the installer
            self.quit()
            return
        # The application has one instance. Starting it again, or clicking
        # one of its notifications, lands here a second time.
        window = self.get_active_window()
        if window is not None:
            window.present()
            return
        try:
            self.installer = Installer(self._on_finished, self._on_error, self._on_stopped)
            state, step, fraction, key, mok, message = self.installer.status()
        except dbus.DBusException:
            if self._window_closed:
                # "Keep Using Bluefin" has dismissed the install, and the
                # application is only still here to say when the apps are
                # in. Quitting now would lose that notification.
                return
            # No install daemon (an installed system), or this user may not
            # use it.
            self.quit()
            return
        if self._window_closed:
            # The final page was closed with the apps still coming in, and
            # is being opened again: the recovery key is still there to
            # show. From here a window keeps the application alive.
            self._window_closed = False
            self.release()

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.win = InstallerWindow()
        self.win.set_application(self)
        if state not in ('idle', 'preparing'):
            self.resume(state, step, fraction, message)
            self.win.present()
            return
        self._disk_selector = DiskSelector()
        self._disk_selector.DiskList.connect("row-selected", self._disk_selected)
        self._disk_selector.HomeDiskList.connect("row-selected", self._home_option_changed)
        self._disk_selector.SeparateHomeRow.connect("notify::active", self._home_option_changed)
        self._install_button = InstallButton(self, self._disk_selector)
        sb_enabled, key_enrolled = self.installer.secure_boot_state()
        row = self._disk_selector.SecureBootRow
        if key_enrolled:
            row.set_active(True)
            row.set_sensitive(False)
            row.set_subtitle(_("Already set up. Nothing more to do."))
        else:
            row.set_subtitle(_("Needed by some anti-cheat games. You confirm Bluefin's key on the next restart with the password: dakota"))
        def on_sb_toggled(*args):
            self.installer.secure_boot = row.get_active()
        row.connect("notify::active", on_sb_toggled)
        self.installer.secure_boot = row.get_active()
        self._set_up_encryption(self._disk_selector)
        def on_try():
            # "Install Bluefin" in the app grid opens the installer again.
            self.quit()
        def on_install():
            self._load_disks()
            self.win.Header.pack_end(self._install_button)
            self.win.NavigationView.push(self._disk_selector)
        install_or_live = InstallOrLive(on_try, on_install)
        logo = '/usr/share/pixmaps/img-logo-icon.svg'
        if os.path.exists(logo):
            install_or_live.StatusPage.set_paintable(Gdk.Texture.new_from_filename(logo))
        self.win.NavigationView.push(install_or_live)
        self.win.present()

if __name__ == '__main__':
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    mainloop = GLib.MainLoop()
    # A window's application ID on Wayland is the program name, which for a
    # script is its file name. The desktop matches the window to the desktop
    # entry by that ID, so it has to be the application's.
    GLib.set_prgname("org.projectbluefin.Installer")
    app = InstallerApp(mainloop, application_id="org.projectbluefin.Installer")
    app.run(sys.argv)
