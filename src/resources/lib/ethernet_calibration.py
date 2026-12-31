# SPDX-License-Identifier: GPL-2.0-or-later
"""Kodi client for the OS-owned, local Ethernet calibration service."""

import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

import xbmc
import xbmcgui
import xbmcvfs
import log
import oe
import ui_tools

SOCKET_PATH = '/run/ethernet-calibration/control'
TITLE = 33620
HTTPS_BACKEND = 'cloudflare_https'
SHARE_KIND = 'share_receive_checked'
SHARE_PROTOCOLS = ('smb://', 'nfs://')
VIDEO_EXTENSIONS = ('.mkv', '.mp4', '.m4v', '.m2ts', '.mts', '.ts', '.avi', '.mov', '.wmv',
                    '.mpg', '.mpeg', '.vob', '.iso', '.webm')
MIN_AUTO_BYTES = 1_000_000_000
MIN_FOUND_BYTES = 256 * 1024 ** 2
READ_CHUNK = 1024 ** 2
STATUS_RETRIES = 20
READ_LIMIT_BYTES = 64 * 1024 ** 3
READ_LIMIT_SECONDS = 30 * 60
SEARCH_LIMITS = {'depth': 3, 'folders': 200, 'files': 2000, 'seconds': 15}
LINK_WAIT_SECONDS = 20
LINK_CHECK_PHASES = ('cleared', 'restored', 'manually_set', 'cancelled', 'failed',
                     'corruption', 'inconclusive', 'public_complete')
CONTROL_PHASES = ('clearing', 'restoring', 'manual_saving')
READER_STOP_SECONDS = 3
PROMPT_STATE = 'service.coreelec.settings.ethernet.prompt'
PROMPT_MIN_CRC_ERRORS = 3
RECOVERY_MENU = ((33637, 'restore'), (33638, 'clear'), (33686, 'manual'))
MENU = ((33792, 'automatic'), (33793, 'share'), (33794, 'iperf')) + RECOVERY_MENU
SHARE_RESULT = {'no_timing': 33772, 'no_traffic': 33773, 'too_slow': 33774, 'not_onboard': 33775}
SPEED_RESULT = {'probe': 33812, 'send': 33813, 'receive': 33814, 'share': 33815}
HEALTH = {'healthy': 33621, 'corruption': 33622, 'unknown': 33623,
          'insufficient_traffic': 33624, 'link_down': 33625,
          'unsupported': 33626, 'calibrating': 33627, 'reconnecting': 33662}
PHASE = {'starting': 33627, 'scanning': 33632, 'verifying_send': 33633,
         'verifying_receive': 33634, 'saving': 33635,
         'clearing': 33656, 'restoring': 33658, 'verification_failed': 33660,
         'diagnosing': 33663, 'resolving': 33674,
         'public_scanning': 33683, 'public_verifying': 33684,
         'public_recovering': 33685, 'manual_saving': 33691,
         'checking_server': 33790, 'share_checking': 33768, 'share_scanning': 33632,
         'share_verifying': 33769}


class LostReply(OSError):
    """The request reached the service but no usable reply came back."""


def request(action, **kwargs):
    payload = dict(kwargs, version=1, action=action)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(3)
        client.connect(SOCKET_PATH)
        client.sendall(json.dumps(payload).encode())
        try:
            message = client.recv(8193)
        except OSError as error:
            raise LostReply('No reply to %s: %s' % (action, error)) from error
    if not message:
        raise LostReply('Empty reply to %s' % action)
    if len(message) > 8192:
        raise LostReply('Calibration service response is too large')
    try:
        response = json.loads(message)
    except ValueError as error:
        raise LostReply('Unreadable reply to %s: %s' % (action, error)) from error
    if not isinstance(response, dict):
        raise ValueError(oe._(33647))
    if response.get('version') != 1 or response.get('ok') is not True:
        raise ValueError(response.get('error', oe._(33647)))
    return response


def timing_values(status):
    if status.get('busy'):
        return oe._(33742), oe._(33759)
    if status.get('supported') is False:
        return oe._(33626), oe._(33626)
    timing = status.get('timing')
    if timing is None:
        return oe._(33647), oe._(33647)
    maximum = 63 if status.get('max_index') == 63 else 31
    index, state = timing['index'], timing['state']
    if type(index) is not int or not 0 <= index <= maximum or type(timing['factory']) is not bool:
        raise ValueError('Invalid Ethernet timing status')
    current = oe._(33712 if timing['factory'] else 33711) % index
    profile = status['profile']
    saved = profile.get('configured_index')
    if saved is not None and (type(saved) is not int or not 0 <= saved <= maximum):
        raise ValueError('Invalid saved Ethernet timing')
    if state == 'pending':
        value, info = oe._(33738), oe._(33744) % current
    elif state == 'failed':
        value, info = oe._(33739), oe._(33745) % current
    elif state == 'temporary':
        value, info = oe._(33737) % index, oe._(33746) % current
    elif state == 'applied':
        info = oe._(33743) % current
        if saved is None:
            value = oe._(33734) % index if timing['factory'] else oe._(33740) % index
            if profile['state'] != 'not_saved':
                value = oe._(33741) % current
        elif profile['state'] == 'applied' and saved == index and not timing['factory']:
            value = oe._(33733) % index
        else:
            value = oe._(33736 if timing['factory'] else 33735) % (index, saved)
    else:
        raise ValueError('Invalid Ethernet application state')
    if saved is None:
        info += '\n' + oe._(33748 if profile['state'] == 'not_saved' else 33749)
    else:
        info += '\n' + oe._(33747) % saved
        applied = state == 'applied' and profile['state'] == 'applied' and saved == index and not timing['factory']
        info += '\n' + oe._(33750 if applied else 33752 if state in ('pending', 'failed') else 33751)
        kind = profile.get('kind', 'lan_gigabit')
        verified = status.get('last_verification')
        if kind == 'manual_unverified':
            info += '\n' + oe._(33753)
        elif kind == SHARE_KIND:
            if verified and verified.get('kind') == kind and verified.get('index') == saved and (
                    'receive_bps' in verified):
                info += '\n' + oe._(33782) % int(verified['receive_bps'] / 1_000_000)
            else:
                info += '\n' + oe._(33783)
        elif kind == 'public_error_checked':
            https = profile.get('traffic_backend') in (HTTPS_BACKEND, 'cloudflare_https_experimental')
            info += '\n' + oe._(33757 if https else 33756)
        elif kind == 'lan_gigabit':
            if verified and verified.get('kind', 'lan_gigabit') == kind and verified.get('index', saved) == saved and (
                    'send_bps' in verified and 'receive_bps' in verified):
                info += '\n' + oe._(33755) % (verified['send_bps'] / 1_000_000,
                                              verified['receive_bps'] / 1_000_000)
            else:
                info += '\n' + oe._(33754)
        if profile.get('margin') == 'reduced':
            info += '\n' + oe._(33650)
        info += '\n' + oe._(33758)
    if status.get('application_error'):
        info += '\n' + oe._(33655)
    return value, info


def health_text(health):
    """Retained verdicts say when they were last measured; other states are as reported."""
    state = health['state']
    measured = health.get('measured_at')
    if state == 'healthy' and type(measured) is int:
        strings = (33621, 33800, 33801, 33802, 33803)
    elif state == 'corruption' and health.get('retained') and type(measured) is int:
        strings = (33622, 33804, 33805, 33806, 33807)
    else:
        return oe._(HEALTH.get(state, 33623))
    age = time.time() - measured
    if age < 0:
        # The clock was not set yet when it was measured, or has since moved back.
        return oe._(strings[0])
    minutes = int(age // 60)
    if minutes < 1:
        return oe._(strings[1])
    if minutes < 60:
        return oe._(strings[2]) % minutes
    if minutes < 48 * 60:
        return oe._(strings[3]) % (minutes // 60)
    return oe._(strings[4]) % (minutes // (24 * 60))


def row_values(status):
    state = status['health']['state']
    color = ('red' if state == 'corruption' or status.get('application_error') else
             'green' if state == 'healthy' else 'orange')
    health = oe._(33655) if status.get('application_error') else health_text(status['health'])
    current, _ = timing_values(status)
    return {'CalibrationHealth': '[COLOR %s]%s[/COLOR]' % (color, health),
            'CalibrationTiming': current}


def rows_status():
    """Row values, help text and whether this box has a calibration service at all."""
    supported = True
    try:
        status = request('status')
        supported = status.get('supported') is not False
        values, info = row_values(status), timing_values(status)[1]
    except (OSError, ValueError, KeyError, TypeError) as error:
        # No socket means no calibration service on this box; that is not an error.
        missing = isinstance(error, FileNotFoundError)
        supported = not missing
        # A stale socket after a service crash refuses every 2 s refresh; keep that quiet too.
        quiet = missing or isinstance(error, ConnectionRefusedError)
        log.log('Ethernet calibration status unavailable: %s' % error, log.DEBUG if quiet else log.ERROR)
        values = {name: oe._(33647) for name in ('CalibrationHealth', 'CalibrationTiming')}
        info = oe._(33647)
    return values, info, supported


def menu_status(with_help=False):
    values, info, _ = rows_status()
    return (values, info) if with_help else values


def refresh_rows(window, stop=None):
    rows = getattr(window, 'calibration_rows', None)
    if not rows or stop is not None and stop.is_set():
        return
    values, info = menu_status(with_help=True)
    if window.calibration_rows is not rows or stop is not None and stop.is_set():
        return
    # Retain constructed items, never borrowed native wrappers from a resettable list.
    for entry, item in tuple(rows.items()):
        item.setProperty('value', values[entry])
        if entry == 'CalibrationTiming':
            item.setProperty('InfoText', info)
    position = window.calibration_positions.get('CalibrationTiming')
    if position is not None and window.visible and window.getFocusId() == position[0]:
        control = window.getControl(position[0])
        selected = control.getSelectedPosition()
        if selected == position[1] and window.calibration_rows is rows and (
                stop is None or not stop.is_set()):
            window.setProperty('InfoText', info)


class NumericEntry(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        self.heading = kwargs['heading']
        self.kind = kwargs['kind']
        self.value = kwargs['default']
        self.octets = self.value.split('.') if self.kind == 3 else []
        self.block = 0
        self.dirty = False
        self.result = None
        self.minimum = kwargs.get('minimum', 1)
        self.maximum = kwargs.get('maximum', 65535)
        self.error = {(0, 31): 33693, (0, 63): 33817}.get((self.minimum, self.maximum), 33673)

    def onInit(self):
        self.getControl(1).setLabel(oe._(self.heading))
        self.getControl(20).setVisible(self.kind == 3)
        self.getControl(22).setVisible(self.kind == 3)
        for identifier, label in ((20, 33670), (22, 33671), (23, 33672)):
            self.getControl(identifier).setLabel(oe._(label))
        self.render()

    def render(self):
        text = self.value
        if self.kind == 3:
            text = '.'.join('[COLOR yellow]%s[/COLOR]' % value if index == self.block else value
                            for index, value in enumerate(self.octets))
        self.getControl(4).setLabel(text)

    def number(self, digit):
        self.getControl(5).setLabel('')
        if self.kind == 3:
            value = int(self.octets[self.block]) * 10 + digit if self.dirty else digit
            if value > 255:
                self.getControl(5).setLabel(oe._(33673))
                return
            self.octets[self.block] = str(value)
            self.dirty = True
        else:
            text = self.value + str(digit) if self.dirty else str(digit)
            if len(text) > 5:
                self.getControl(5).setLabel(oe._(33673))
                return
            self.value = text
            self.dirty = True
        self.render()

    def move(self, direction):
        if self.kind == 3:
            self.block = max(0, min(3, self.block + direction))
            self.dirty = False
            self.render()

    def delete(self):
        if self.kind == 3:
            if not self.dirty and self.block:
                self.block -= 1
            self.octets[self.block] = self.octets[self.block][:-1] or '0'
        else:
            self.value = self.value[:-1]
        self.dirty = True
        self.getControl(5).setLabel('')
        self.render()

    def confirm(self):
        value = '.'.join(self.octets) if self.kind == 3 else self.value
        try:
            if self.kind == 3:
                address = ipaddress.IPv4Address(value)
                if address.is_unspecified:
                    raise ValueError('Unspecified address')
            elif not value.isdecimal() or not self.minimum <= int(value) <= self.maximum:
                raise ValueError('Invalid numeric value')
        except ValueError:
            self.getControl(5).setLabel(oe._(self.error))
            return
        self.result = value
        self.close()

    def onClick(self, identifier):
        if 10 <= identifier <= 19:
            self.number(identifier - 10)
        elif identifier == 20:
            self.move(-1)
        elif identifier == 22:
            self.move(1)
        elif identifier == 23:
            self.delete()
        elif identifier == 21:
            self.confirm()
        elif identifier == 24:
            self.result = None
            self.close()

    def onAction(self, action):
        identifier = action.getId()
        if identifier in (9, 10, 92):
            self.result = None
            self.close()
        elif 58 <= identifier <= 67:
            self.number(identifier - 58)
        elif identifier == 110:
            self.delete()
        elif identifier == 135:
            self.confirm()
        elif identifier == 14:
            self.move(1)
        elif identifier == 15:
            self.move(-1)


def prompt(heading, input_type, default, minimum=1, maximum=65535):
    bounds = {} if (minimum, maximum) == (1, 65535) else dict(minimum=minimum, maximum=maximum)
    dialog = NumericEntry('service-CoreELEC-Ethernet-Numeric.xml', oe.__cwd__, 'Default',
                          heading=heading, kind=input_type, default=default, **bounds)
    dialog.doModal()
    return dialog.result


def speed_message(state):
    label = SPEED_RESULT.get(state.get('speed_check'))
    if label and 'measured_bps' in state and 'required_bps' in state:
        return oe._(label) % (state['measured_bps'] // 1_000_000, state['required_bps'] // 1_000_000)
    return None


def share_result_message(state):
    phase = state['phase']
    if phase == 'complete':
        if not state.get('changed', True):
            return oe._(33776)
        return oe._(33771) % int(state.get('receive_bps', 0) / 1_000_000)
    if phase == 'cancelled':
        return oe._(33777)
    reason = state.get('reason')
    if reason in ('too_slow', 'slow_timings'):
        speed = speed_message(state)
        if speed:
            return speed
    if reason in SHARE_RESULT:
        return oe._(SHARE_RESULT[reason])
    if reason == 'unreachable':
        return oe._(33778)
    return result_message(state)


def result_message(state):
    phase = state['phase']
    if phase == 'complete':
        if state.get('changed') is False:
            return oe._(33795)
        text = oe._(33646)
        if state.get('profile', {}).get('margin') == 'reduced':
            text += '\n' + oe._(33650)
        return text
    if phase == 'public_complete':
        return oe._(33682)
    if phase == 'manually_set':
        return oe._(33692) % state['index']
    if phase in ('cleared', 'restored', 'cancelled'):
        return oe._({'cleared': 33657, 'restored': 33661, 'cancelled': 33648}[phase])
    if phase == 'diagnostic_complete':
        return oe._({'no_errors': 33664, 'corruption': 33665,
                     'inconclusive': 33666}[state['diagnostic']['state']])
    if phase in ('inconclusive', 'corruption', 'failed'):
        text = oe._({'inconclusive': 33729, 'corruption': 33731, 'failed': 33730}[phase])
        speed = speed_message(state)
        if state.get('reason') == 'too_slow' and speed:
            return text + '\n' + speed
        if state.get('error'):
            text += '\n' + state['error']
        return text
    return oe._(33647)


def progress_values(state, cancelled=False):
    phase = state['phase']
    lines = [oe._(PHASE.get(phase, 33627))]
    percent = 0
    if type(state.get('candidate')) is int:
        if 'candidate_number' in state:
            lines.append(oe._(33721) % (state['candidate'], state['candidate_number'],
                                       state['candidate_total']))
        else:
            lines.append(oe._(33711) % state['candidate'])
    if 'verification_round' in state:
        lines[0] += ' / ' + oe._(33651) % (state['verification_round'], state['verification_rounds'])
    activity = state.get('activity')
    if activity == 'reconnecting':
        remaining = state.get('recovery_remaining_seconds')
        lines.append(oe._(33724) % max(0, int(remaining + .999)) if remaining is not None
                     else oe._(33662))
    elif activity in ('applying', 'connecting'):
        lines.append(oe._(33723 if activity == 'applying' else 33725))
    if 'target_bytes' in state and state['target_bytes'] > 0:
        lines.append(oe._(33726) % (state['received_bytes'] / 1_000_000,
                                   state['target_bytes'] / 1_000_000))
        percent = min(99, int(100 * state['received_bytes'] / state['target_bytes']))
    if activity in ('traffic', 'receiving'):
        traffic = oe._(33727) % (int(state.get('traffic_seconds', 0)), state['traffic_target_seconds'])
        if 'target_bytes' in state:
            lines[-1] += ' / ' + traffic
        else:
            lines.append(traffic)
    elapsed = max(0, int(state.get('elapsed_seconds', 0)))
    lines.append(oe._(33722) % (elapsed // 60, elapsed % 60))
    if state.get('server'):
        lines[-1] += ' / ' + state['server']
    if cancelled:
        lines = [oe._(33728), lines[-1]]
    return percent, '\n'.join(lines)


def share_progress_values(state, cancelled=False):
    """Short progress text for Fix Ethernet: one status line and a rough time left."""
    if cancelled:
        return 0, oe._(33728)
    phase = state['phase']
    number, total = state.get('candidate_number'), state.get('candidate_total')
    if phase == 'share_scanning' and type(number) is int and type(total) is int and total > 0:
        line = oe._(33767) % (number, total)
        percent = min(80, int(80 * (number - 1) / total))
        remaining = (total - number + 1) * 20 + 60
    elif phase in ('share_verifying', 'verification_failed', 'saving'):
        line = oe._(33769)
        percent, remaining = 85, 40
    else:
        line = oe._(33768)
        percent, remaining = 0, None
    if remaining is None:
        return percent, line
    minutes = (remaining + 59) // 60
    return percent, line + '\n' + (oe._(33770) % minutes if minutes > 1 else oe._(33787))


def try_cancel():
    try:
        request('cancel')
        return True
    except (OSError, ValueError) as error:
        log.log('Ethernet cancel request failed: %s' % error, log.WARNING)
        return False


def send(action, **kwargs):
    """Sends a job request once; a lost reply leaves the outcome unknown, so ask the service."""
    try:
        request(action, **kwargs)
    except (LostReply, socket.timeout) as error:
        log.log('Ethernet %s reply lost: %s' % (action, error), log.WARNING)
        try:
            if request('status').get('busy'):
                return
        except (OSError, ValueError) as status_error:
            log.log('Ethernet status after lost reply failed: %s' % status_error, log.WARNING)
        raise ValueError(oe._(33798))


def link_warning(state, dialog, monitor):
    """After a timing change, warn when Ethernet comes back slower than gigabit."""
    if state.get('phase') not in LINK_CHECK_PHASES or 'adapter' not in state:
        return None
    # A link that was already slower than gigabit before this action was not slowed by it, so
    # only a lost carrier is worth reporting; older daemons do not report the earlier link.
    already_slow = not (state.get('link_before') or {}).get('gigabit_full', True)
    deadline = time.monotonic() + LINK_WAIT_SECONDS
    # Kodi shares one progress window; if Cancel is still set, it is stale and must not skip.
    stale_cancel = dialog.iscanceled()
    dialog.update(0, oe._(33797))
    while True:
        adapter = state.get('adapter') or {}
        if adapter.get('gigabit_full'):
            return None
        speed = adapter.get('speed_mbps')
        if adapter.get('carrier') and type(speed) is int and 0 < speed < 1000:
            return None if already_slow else oe._(33796) % speed
        if time.monotonic() >= deadline:
            return oe._(33799) if adapter.get('carrier') is False else None
        if monitor.waitForAbort(1) or not stale_cancel and dialog.iscanceled():
            return None
        try:
            state = request('status')
        except (OSError, ValueError) as error:
            log.log('Ethernet link check poll failed: %s' % error, log.DEBUG)


def progress(reader=None, control=False):
    """Follows the running job; control marks a clear, restore or manual save that can't be cancelled."""
    dialog = xbmcgui.DialogProgress()
    dialog.create(oe._(TITLE), oe._(33768 if reader else 33627))
    # Kodi's screensaver swallows the first Back/Stop press, so keep it off while a test runs.
    xbmc.executebuiltin('InhibitScreensaver(true)')
    monitor = xbmc.Monitor()
    cancelled = False
    closed = False
    failures = 0
    state = {'phase': 'checking'}
    try:
        while not monitor.abortRequested():
            # A busy daemon can miss a poll; keep the dialog (and Stop) until it answers again.
            try:
                state = request('status')
                failures = 0
            except (OSError, ValueError) as error:
                failures += 1
                log.log('Ethernet status poll failed: %s' % error, log.WARNING)
                # A clear, restore or manual save cannot be cancelled and may have finished.
                control = control or state.get('phase') in CONTROL_PHASES
                if failures > STATUS_RETRIES:
                    if control:
                        raise ValueError(oe._(33798))
                    try_cancel()
                    raise ValueError(oe._(33647))
                if dialog.iscanceled() and not cancelled and not control:
                    cancelled = try_cancel()
                if monitor.waitForAbort(0.5):
                    if not control:
                        try_cancel()
                    return
                continue
            if not state['busy']:
                # The movie reader must not keep the share busy behind the result dialog.
                if reader is not None:
                    reader.stop(wait=READER_STOP_SECONDS)
                message = share_result_message(state) if reader else result_message(state)
                if 'adapter' in state and state.get('phase') in LINK_CHECK_PHASES and dialog.iscanceled():
                    # Kodi keeps Cancel set; a fresh dialog lets a new press skip the link check.
                    # Skin close animations would reopen the same window, so close it at once.
                    dialog.close()
                    xbmc.executebuiltin('Dialog.Close(progressdialog,true)', True)
                    dialog = xbmcgui.DialogProgress()
                    dialog.create(oe._(TITLE), oe._(33797))
                warning = link_warning(state, dialog, monitor)
                if warning:
                    message += '\n' + warning
                dialog.close()
                closed = True
                if monitor.abortRequested():
                    return
                xbmcgui.Dialog().ok(oe._(TITLE), message)
                return
            if reader is not None:
                try:
                    request('traffic', bytes=reader.total)
                except (OSError, ValueError) as error:
                    log.log('Share traffic report skipped: %s' % error, log.DEBUG)
            can_cancel = not control and state['phase'] not in CONTROL_PHASES
            if dialog.iscanceled() and not cancelled and can_cancel:
                cancelled = try_cancel()
            if reader is not None:
                percent, message = share_progress_values(state, cancelled)
            else:
                percent, message = progress_values(state, cancelled)
            dialog.update(percent, message)
            if monitor.waitForAbort(0.25):
                if can_cancel:
                    try_cancel()
                return
        if not control and state.get('phase') not in CONTROL_PHASES:
            try_cancel()
    finally:
        if reader is not None:
            reader.stop()
        xbmc.executebuiltin('InhibitScreensaver(false)')
        if not closed:
            dialog.close()


def masked(path):
    return re.sub(r'(?<=://)[^/@]*@', '***@', path)


def mounts():
    """Map mountpoints to (mount ID, server IPv4). Local mounts mask network parents."""
    result = {}
    try:
        with open('/proc/self/mountinfo', encoding='utf-8', errors='surrogateescape') as lines:
            for line in lines:
                left, _, right = line.partition(' - ')
                fields, fs = left.split(), right.split()
                if len(fields) < 6 or len(fs) < 3:
                    continue
                root = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4])
                address = None
                if fs[0] in ('nfs', 'nfs4', 'cifs', 'smb3'):
                    # addr is the connected server, not clientaddr or the NFS mount daemon.
                    for option in fs[2].split(','):
                        if option.startswith('addr='):
                            try:
                                address = str(ipaddress.IPv4Address(option[5:]))
                            except ValueError:
                                pass
                result[root] = (fields[0], address)
    except OSError:
        return {}
    return result


def mounted_address(path):
    """Check the selected file's actual mount, following symlinks, in a cancellable worker."""
    if not path.startswith('/'):
        return None
    try:
        fd = os.open(path, os.O_PATH)
        try:
            with open('/proc/self/fdinfo/%d' % fd) as info:
                mount_id = next((line.split()[1] for line in info if line.startswith('mnt_id:')), None)
            return next((addr for number, addr in mounts().values() if number == mount_id), None)
        finally:
            os.close(fd)
    except OSError:
        return None


def is_share(path, table):
    if not isinstance(path, str):
        return False
    if not path.startswith('/'):
        return path.lower().startswith(SHARE_PROTOCOLS)
    # Keep database filtering free of filesystem access, even for an offline NAS.
    path = os.path.normpath(path)
    while path not in table:
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent
    return table[path][1] is not None


def file_size(path):
    try:
        return int(xbmcvfs.Stat(path).st_size())
    except Exception as error:
        log.log('Cannot stat %s: %s' % (masked(path), error), log.DEBUG)
        return 0


def recent_share_files(table, limit=20):
    """Most recently played network files from Kodi's newest video database, read-only."""
    folder = xbmcvfs.translatePath('special://database/')
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    found = [(int(match.group(1)), name) for name in names
             for match in [re.fullmatch(r'MyVideos(\d+)\.db', name)] if match]
    if not found:
        return []
    database = Path(folder, max(found)[1])
    query = ("SELECT path.strPath, files.strFilename FROM files JOIN path ON files.idPath = path.idPath "
             "WHERE files.lastPlayed IS NOT NULL AND files.lastPlayed != '' AND "
             "is_share(path.strPath) "
             "ORDER BY files.lastPlayed DESC LIMIT ?")
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.create_function('is_share', 1, lambda path: is_share(path, table))
            rows = db.execute(query, (limit,)).fetchall()
    except sqlite3.Error as error:
        log.log('Video database unavailable: %s' % error, log.WARNING)
        return []
    return [parent + name for parent, name in rows
            if isinstance(parent, str) and isinstance(name, str) and name and
            not name.startswith('stack://') and is_share(parent + name, table)]


def network_sources(table):
    """Network video source roots from Kodi's sources.xml."""
    try:
        tree = ET.parse(xbmcvfs.translatePath('special://profile/sources.xml'))
    except (OSError, ET.ParseError):
        return []
    return [node.text for node in tree.findall('./video/source/path') if is_share(node.text, table)]


def largest_video(root, deadline, table, stop=None):
    """Bounded breadth-first walk of one source; returns the largest video file or None."""
    best, best_size = None, MIN_FOUND_BYTES - 1
    queue, folders, files = [(root, 0)], 0, 0
    while queue and folders < SEARCH_LIMITS['folders'] and files < SEARCH_LIMITS['files']:
        if time.monotonic() > deadline or stop is not None and stop():
            break
        folder, depth = queue.pop(0)
        if not is_share(folder, table):
            continue
        folders += 1
        try:
            subfolders, names = xbmcvfs.listdir(folder)
        except Exception as error:
            log.log('Cannot list %s: %s' % (masked(folder), error), log.DEBUG)
            continue
        base = folder if folder.endswith('/') else folder + '/'
        for name in names:
            if files >= SEARCH_LIMITS['files'] or time.monotonic() > deadline:
                break
            if not name.lower().endswith(VIDEO_EXTENSIONS):
                continue
            files += 1
            if not is_share(base + name, table):
                continue
            size = file_size(base + name)
            if size > best_size:
                best, best_size = base + name, size
        if depth < SEARCH_LIMITS['depth']:
            queue.extend((base + name + '/', depth + 1) for name in subfolders)
    return best


def choose_file(stop=None):
    """Pick a test file: recent network file of 1 GB or more, else the largest video in its source."""
    table = mounts()
    recent = recent_share_files(table)
    deadline = time.monotonic() + SEARCH_LIMITS['seconds']
    for path in recent:
        if stop is not None and stop() or time.monotonic() > deadline:
            break
        if xbmcvfs.exists(path) and file_size(path) >= MIN_AUTO_BYTES:
            return path
    if stop is not None and stop():
        return None
    sources = network_sources(table)
    owners = [root for path in recent for root in sources if path.startswith(root)]
    deadline = time.monotonic() + SEARCH_LIMITS['seconds']
    for root in dict.fromkeys(owners + sources):
        found = largest_video(root, deadline, table, stop)
        if found is not None:
            return found
        if time.monotonic() > deadline:
            break
    return None


def share_address(path):
    """IPv4 address of the share host, so the service can check it uses onboard Ethernet."""
    host = urllib.parse.urlsplit(path).hostname
    if not host:
        return None
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except (OSError, IndexError):
        return None


def background(work, cancelled):
    """Runs a slow network lookup in a worker so Cancel still works; returns (finished, result)."""
    result = []

    def run():
        try:
            result.append(work())
        except Exception as error:
            log.log('Fix Ethernet lookup failed: %s' % error, log.WARNING)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    while worker.is_alive():
        if cancelled():
            return False, None
        worker.join(0.25)
    # Cancel pressed while the worker was finishing must still count.
    if cancelled():
        return False, None
    return True, result[0] if result else None


def latched(cancelled):
    """Remembers a Cancel press so every later check sees it."""
    seen = []

    def check():
        if not seen and cancelled():
            seen.append(True)
        return bool(seen)
    return check


class ShareReader(threading.Thread):
    """Reads the chosen file through Kodi's VFS and counts bytes; never writes."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.total = 0
        self.stopping = threading.Event()
        self.accessible = threading.Event()

    def run(self):
        started = time.monotonic()
        while (not self.stopping.is_set() and self.total < READ_LIMIT_BYTES and
               time.monotonic() - started < READ_LIMIT_SECONDS):
            before = self.total
            handle = None
            try:
                handle = xbmcvfs.File(self.path)
                # A badly timed link can stall bulk reads for tens of seconds, so an opened
                # file is enough to start; trying timings is what makes the reads flow.
                if handle.size() > 0:
                    self.accessible.set()
                while (not self.stopping.is_set() and self.total < READ_LIMIT_BYTES and
                       time.monotonic() - started < READ_LIMIT_SECONDS):
                    data = handle.readBytes(READ_CHUNK)
                    if not data:
                        break
                    self.total += len(data)
                    self.accessible.set()
            except Exception as error:
                log.log('Share read interrupted for %s: %s' % (masked(self.path), error), log.DEBUG)
            finally:
                if handle is not None:
                    handle.close()
            if self.total == before:
                self.stopping.wait(0.5)

    def ready(self, seconds=45, cancelled=None):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.accessible.wait(0.25):
                return True
            if cancelled is not None and cancelled():
                return None
        return self.accessible.is_set()

    def stop(self, wait=0):
        """Stops reading; with wait, gives an active read a bounded time to end and close."""
        self.stopping.set()
        if not wait or not self.is_alive():
            return
        deadline = time.monotonic() + wait
        monitor = xbmc.Monitor()
        while self.is_alive() and time.monotonic() < deadline and not monitor.abortRequested():
            self.join(0.1)
        if self.is_alive():
            log.log('Share read still active for %s after %ss' % (masked(self.path), wait), log.WARNING)


def pause_playback():
    player = xbmc.Player()
    if player.isPlaying() and not xbmc.getCondVisibility('Player.Paused'):
        player.pause()


@log.log_function()
def open_dialog():
    """Read an automatically or manually selected network movie while timings are tried."""
    reader = None
    try:
        status = request('status')
        if status['busy']:
            progress()
            return
        if not status['supported']:
            xbmcgui.Dialog().ok(oe._(TITLE), oe._(33626))
            return
        dialog = xbmcgui.Dialog()
        while True:
            choice = dialog.yesnocustom(oe._(TITLE), oe._(33761), oe._(33763), oe._(33781), oe._(33762))
            if choice == 2:
                dialog.textviewer(oe._(TITLE), oe._(33764))
                continue
            if choice != 1:
                return
            break
        selection = dialog.select(oe._(33765), [oe._(33810), oe._(33811)], preselect=0)
        if selection not in (0, 1):
            return
        path = None
        if selection == 0:
            searching = xbmcgui.DialogProgress()
            searching.create(oe._(TITLE), oe._(33768))
            stop = threading.Event()
            try:
                finished, path = background(lambda: choose_file(stop.is_set), searching.iscanceled)
                finished = finished and not searching.iscanceled()
            finally:
                stop.set()
                searching.close()
            if not finished:
                return
        if path is None:
            path = dialog.browse(1, oe._(33765), 'video')
            if not path:
                return
        address = None
        if not path.lower().startswith(SHARE_PROTOCOLS):
            checking = xbmcgui.DialogProgress()
            checking.create(oe._(TITLE), oe._(33768))
            try:
                finished, address = background(lambda: mounted_address(path), checking.iscanceled)
            finally:
                checking.close()
            if not finished:
                return
            if not address:
                dialog.ok(oe._(TITLE), oe._(33784))
                return
        log.log('Fix Ethernet test file: %s' % masked(path), log.INFO)
        pause_playback()
        reader = ShareReader(path)
        reader.start()
        opening = xbmcgui.DialogProgress()
        opening.create(oe._(TITLE), oe._(33768))
        cancelled = latched(opening.iscanceled)
        try:
            finished = True
            ready = reader.ready(cancelled=cancelled)
            if ready and address is None and not cancelled():
                # NetBIOS-only names may not resolve; the service then skips its route check.
                finished, address = background(lambda: share_address(path), cancelled)
            if ready and (not finished or cancelled()):
                ready = None
        finally:
            opening.close()
        if ready is None:
            return
        if not ready:
            reader.stop(wait=READER_STOP_SECONDS)
            dialog.ok(oe._(TITLE), oe._(33766))
            return
        send('start', backend='share', address=address)
        progress(reader=reader)
    except (OSError, ValueError, KeyError, TypeError) as error:
        log.log('Fix Ethernet failed: %s' % error, log.ERROR)
        if reader is not None:
            reader.stop(wait=READER_STOP_SECONDS)
        xbmcgui.Dialog().ok(oe._(TITLE), str(error))
    finally:
        if reader is not None:
            reader.stop()


def notifications_enabled():
    return oe.read_setting('ethernet', 'calibration_prompt') != 'never'


def set_notifications_enabled(enabled):
    oe.write_setting('ethernet', 'calibration_prompt', 'ask' if enabled else 'never')


class CorruptionWatch:
    """Offer Fix Ethernet once per Kodi session, deferring the dialog during playback."""

    def __init__(self):
        # The Home window survives a service restart but not a Kodi restart.
        self.state = xbmcgui.Window(10000).getProperty(PROMPT_STATE)

    def mark(self, state):
        self.state = state
        xbmcgui.Window(10000).setProperty(PROMPT_STATE, state)

    def poll(self):
        if self.state == 'done':
            return
        try:
            status = request('status')
        except (OSError, ValueError) as error:
            log.log('Ethernet health unavailable: %s' % error, log.DEBUG)
            return
        health = status.get('health', {})
        # The service counts errors since the start of its measurement window.
        # Several polls can report the same error. Never add their deltas.
        errors = health.get('crc_delta')
        warn = (status.get('supported') and not status.get('busy') and
                health.get('state') == 'corruption' and not health.get('retained') and
                type(errors) is int and errors >= PROMPT_MIN_CRC_ERRORS)
        if not warn and self.state != 'pending':
            return

        playing = xbmc.Player().isPlaying()
        if self.state == 'pending' and playing:
            return
        if not warn or not notifications_enabled():
            # A dropped follow-up must not re-arm the playback notification.
            if self.state == 'pending':
                self.mark('done')
            return
        log.log('Fix Ethernet %s: crc_delta=%d window_seconds=%s rx_bytes=%s measured_at=%s' %
                ('notification' if playing else 'dialog', errors, health.get('window_seconds'),
                 health.get('rx_bytes'), health.get('measured_at')), log.INFO)
        if playing:
            self.mark('pending')
            ui_tools.notification(oe._(33779))
            return

        self.mark('done')
        choice = xbmcgui.Dialog().yesnocustom(oe._(TITLE), oe._(33780), oe._(33786),
                                              oe._(33785), oe._(33788))
        if choice == 2:
            set_notifications_enabled(False)
        elif choice == 1 and oe.pin_unlocked():
            open_menu()


def watch(monitor, interval=30):
    watcher = CorruptionWatch()
    while watcher.state != 'done' and not monitor.waitForAbort(interval):
        watcher.poll()


@log.log_function()
def open_manual_dialog():
    try:
        default = ''
        try:
            status = request('status')
        except (FileNotFoundError, ConnectionRefusedError):
            raise
        except (OSError, ValueError) as error:
            # Recovery path: without status there is no default, but saving must stay possible.
            log.log('Ethernet status for manual timing unavailable: %s' % error, log.WARNING)
            status = None
        maximum = 63 if status and status.get('max_index') == 63 else 31
        if status is not None:
            if status['busy']:
                progress()
                return
            if not status['supported']:
                xbmcgui.Dialog().ok(oe._(TITLE), oe._(33626))
                return
            current = (status.get('timing') or {}).get('index', (status.get('profile') or {}).get('index'))
            default = str(current) if type(current) is int and 0 <= current <= maximum else ''
        text = prompt(33816 if maximum == 63 else 33688, 0, default, minimum=0, maximum=maximum)
        if text is None:
            return
        index = int(text)
        if not 0 <= index <= maximum:
            raise ValueError(oe._(33817 if maximum == 63 else 33693))
        if not xbmcgui.Dialog().yesno(oe._(33686), oe._(33687)):
            return
        send('manual', index=index, consent=True)
        progress(control=True)
    except (OSError, ValueError, KeyError, TypeError) as error:
        log.log('Manual Ethernet timing failed: %s' % error, log.ERROR)
        xbmcgui.Dialog().ok(oe._(TITLE), str(error))


def automatic_test(dialog):
    while True:
        choice = dialog.yesnocustom(oe._(TITLE), oe._(33668), oe._(33763), oe._(33781), oe._(33762))
        if choice == 2:
            dialog.textviewer(oe._(TITLE), oe._(33669))
            continue
        if choice == 1:
            pause_playback()
            send('start', backend=HTTPS_BACKEND, public=True, consent=True)
            progress()
        return


def iperf_test(dialog):
    """One iPerf3 option: the address decides whether the internet-consent wording applies."""
    last = oe.read_setting('ethernet', 'iperf_server') or '0.0.0.0'
    address = prompt(33644, 3, last)
    if not address:
        return
    port = prompt(33645, 0, '5201')
    if not port:
        return
    public = ipaddress.ip_address(address).is_global
    if not dialog.yesno(oe._(TITLE), oe._(33643 if public else 33667)):
        return
    oe.write_setting('ethernet', 'iperf_server', address)
    send('start', address=address, port=int(port), public=public, consent=public)
    progress()


@log.log_function()
def open_menu():
    """Fix Ethernet list; every option returns here, only Back on the list itself exits."""
    dialog = xbmcgui.Dialog()
    last = None
    shown_error = None
    while True:
        entries = MENU
        try:
            status = request('status')
            if status['busy']:
                progress()
                return
            if not status['supported']:
                dialog.ok(oe._(TITLE), oe._(33626))
                return
            # Without a link no test can run, but going back to a known timing must stay possible.
            if (status.get('adapter') or {}).get('carrier') is False:
                entries = RECOVERY_MENU
        except (FileNotFoundError, ConnectionRefusedError) as error:
            log.log('Ethernet calibration service missing: %s' % error, log.ERROR)
            dialog.ok(oe._(TITLE), oe._(33647))
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.log('Ethernet calibration request failed: %s' % error, log.ERROR)
            if str(error) != shown_error:
                shown_error = str(error)
                dialog.ok(oe._(TITLE), shown_error)
            entries = RECOVERY_MENU
        keys = [key for label, key in entries]
        picked = dialog.select(oe._(TITLE), [oe._(label) for label, key in entries],
                               preselect=keys.index(last) if last in keys else 0)
        if picked not in range(len(entries)):
            return
        choice = last = keys[picked]
        try:
            if choice == 'automatic':
                automatic_test(dialog)
            elif choice == 'share':
                open_dialog()
            elif choice == 'iperf':
                iperf_test(dialog)
            elif choice in ('restore', 'clear'):
                if dialog.yesno(oe._(TITLE), oe._(33639)):
                    send(choice)
                    progress(control=True)
            elif choice == 'manual':
                open_manual_dialog()
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.log('Ethernet calibration request failed: %s' % error, log.ERROR)
            dialog.ok(oe._(TITLE), str(error))
