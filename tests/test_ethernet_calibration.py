# SPDX-License-Identifier: GPL-2.0-or-later

import ast
import io
import itertools
import json
from contextlib import closing
import importlib.util
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kodi_stubs
kodi_stubs.install()
sys.modules['xbmcgui'].WindowXMLDialog = object

formats = {**dict.fromkeys((33689, 33692, 33711, 33712, 33724), ' %s'),
           33651: ' %s %s', 33721: ' %s %s %s', 33722: ' %s %s',
           33726: ' %s %s', 33727: ' %s %s'}
formats.update(dict.fromkeys((33733, 33734, 33737, 33740, 33741, 33743, 33744,
                             33745, 33746, 33747), ' %s'))
formats.update({33735: ' %s %s', 33736: ' %s %s', 33755: ' %s %s', 33767: ' %s %s'})
formats.update(dict.fromkeys((33770, 33771, 33782, 33796), ' %s'))
formats.update(dict.fromkeys(range(33812, 33816), ' %s %s'))
oe = types.SimpleNamespace(_=lambda number: str(number) + formats.get(number, ''), __cwd__='addon-path')
log = types.SimpleNamespace(log=mock.Mock(), DEBUG=0, INFO=1, WARNING=2, ERROR=3,
                            log_function=lambda: lambda function: function)
tools = types.SimpleNamespace(notification=mock.Mock())
spec = importlib.util.spec_from_file_location('ce_ethernet_client',
    Path(__file__).resolve().parents[1] / 'src/resources/lib/ethernet_calibration.py')
client = importlib.util.module_from_spec(spec)
vfs = types.ModuleType('xbmcvfs')
with mock.patch.dict(sys.modules, {'oe': oe, 'log': log, 'ui_tools': tools, 'xbmcvfs': vfs}):
    spec.loader.exec_module(client)
NumericEntry = client.NumericEntry
REAL_REQUEST = client.request


class EthernetDialogTests(unittest.TestCase):
    def test_status_has_separate_rows_and_uses_unmodified_single_line_layout(self):
        skin = ET.parse(Path(__file__).resolve().parents[1] /
                        'skins/Default/1080i/service-CoreELEC-Settings-mainWindow.xml')
        for layout_name in ('itemlayout', 'focusedlayout'):
            groups = skin.findall('.//' + layout_name + '/control')
            rows = [group for group in groups if group.findtext('visible') ==
                    'String.IsEqual(ListItem.Property(entry), Calibration)']
            self.assertEqual(rows, [])
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/modules/connman.py').read_text())
        module = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                      node.name == 'connman')
        struct = next(node for node in module.body if isinstance(node, ast.Assign) and
                      node.targets[0].id == 'struct')
        ethernet = next(value for key, value in zip(struct.value.keys, struct.value.values)
                        if isinstance(key, ast.Attribute) and key.attr == 'PATH_TECH_ETHERNET')
        rows = ast.literal_eval(ethernet)['settings']
        self.assertTrue({'CalibrationProfile', 'CalibrationTest', 'CalibrationManual'}.isdisjoint(rows))
        self.assertEqual(rows['Calibration']['action'], 'calibrate_ethernet')
        toggle = rows['CalibrationNotifications']
        self.assertEqual((toggle['name'], toggle['InfoText'], toggle['type']), (33808, 33809, 'bool'))
        self.assertNotIn('CalibrationAdvanced', rows)
        methods = {node.name for node in module.body if isinstance(node, ast.FunctionDef)}
        self.assertIn(toggle['action'], methods)
        self.assertIn('calibrate_ethernet', methods)
        self.assertNotIn('calibrate_ethernet_advanced', methods)
        self.assertEqual(rows['CalibrationTiming']['name'], 33732)
        for entry in ('CalibrationHealth', 'CalibrationTiming'):
            self.assertEqual(rows[entry]['action'], '')
            self.assertNotIn(rows[entry]['type'], ('button', 'bool'))
            self.assertLess(rows[entry]['order'], rows['Calibration']['order'])
        for name in ('itemlayout', 'focusedlayout'):
            value = next(node for node in skin.findall('.//' + name + '//control')
                         if node.findtext('info') == 'ListItem.Property(value)')
            self.assertIn('!String.IsEqual(ListItem.Property(Typ), button)',
                          value.findtext('visible'))

    def setUp(self):
        self.dialog = mock.Mock()
        self.status = {'supported': True, 'busy': False,
                       'health': {'state': 'unknown'},
                       'profile': {'state': 'applied', 'kind': 'lan_gigabit', 'configured_index': 30},
                       'timing': {'factory': False, 'index': 30, 'state': 'applied'}}
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(client.xbmcgui, 'Dialog', return_value=self.dialog).start()
        mock.patch.object(client.xbmcgui, 'INPUT_IPADDRESS', 1, create=True).start()
        mock.patch.object(client.xbmcgui, 'INPUT_NUMERIC', 2, create=True).start()
        mock.patch.object(client.xbmc, 'executebuiltin', create=True).start()
        self.request = mock.patch.object(client, 'request', return_value=self.status).start()
        self.settings = {}
        mock.patch.object(client.oe, 'read_setting', create=True,
                          side_effect=lambda module, name: self.settings.get(name)).start()
        mock.patch.object(client.oe, 'write_setting', create=True,
                          side_effect=lambda module, name, value:
                          self.settings.__setitem__(name, value)).start()
        self.progress_patcher = mock.patch.object(client, 'progress')
        self.progress = self.progress_patcher.start()
        self.numeric = mock.patch.object(client, 'NumericEntry').start()
        self.numeric.return_value.result = None

    def menu(self, *choices):
        """Queue Fix Ethernet list picks; the list then gets Back (-1)."""
        queue = list(choices)
        self.dialog.select.side_effect = lambda *args, **kwargs: queue.pop(0) if queue else -1

    def answers(self, values):
        self.numeric.side_effect = [types.SimpleNamespace(result=value, doModal=mock.Mock())
                                    for value in values]

    def test_saved_profile_is_not_a_green_health_result(self):
        self.assertNotIn('[COLOR green]', client.row_values(self.status)['CalibrationHealth'])
        self.status['health']['state'] = 'healthy'
        self.status['profile']['state'] = 'not_saved'
        self.assertIn('[COLOR green]', client.row_values(self.status)['CalibrationHealth'])

    def test_retained_good_health_shows_when_it_was_measured(self):
        cases = [(None, 'No recent packet errors'), (30, 'No packet errors (checked just now)'),
                 (125, 'No packet errors (checked 2 min ago)'),
                 (3 * 3600 + 5, 'No packet errors (checked 3 h ago)'),
                 (47 * 3600, 'No packet errors (checked 47 h ago)'),
                 (3 * 86400, 'No packet errors (checked 3 days ago)'),
                 (-600, 'No recent packet errors')]
        with self.english(), mock.patch.object(client.time, 'time', return_value=1_000_000):
            for age, expected in cases:
                with self.subTest(age=age):
                    health = {'state': 'healthy'}
                    if age is not None:
                        health['measured_at'] = 1_000_000 - age
                    self.status['health'] = health
                    self.assertEqual(client.row_values(self.status)['CalibrationHealth'],
                                     '[COLOR green]%s[/COLOR]' % expected)
            self.status['health'] = {'state': 'insufficient_traffic', 'measured_at': 999_000}
            self.assertEqual(client.row_values(self.status)['CalibrationHealth'],
                             '[COLOR orange]Not enough recent traffic[/COLOR]')

    def test_retained_packet_errors_show_when_they_were_seen(self):
        with self.english(), mock.patch.object(client.time, 'time', return_value=1_000_000):
            for health, expected in (
                    ({'measured_at': 999_000, 'retained': True}, 'Packet errors (seen 16 min ago)'),
                    ({'measured_at': 1_000_000 - 3 * 86400, 'retained': True},
                     'Packet errors (seen 3 days ago)'),
                    ({'measured_at': 999_000}, client.oe._(33622))):
                with self.subTest(health=health):
                    self.status['health'] = dict(health, state='corruption')
                    self.assertEqual(client.row_values(self.status)['CalibrationHealth'],
                                     '[COLOR red]%s[/COLOR]' % expected)

    def test_https_profile_label_does_not_certify_health_or_show_lan_speeds(self):
        self.status['profile'].update(kind='public_error_checked',
                                      traffic_backend='cloudflare_https_experimental')
        values = client.row_values(self.status)
        self.assertIn('33757', client.timing_values(self.status)[1])
        self.assertNotIn('[COLOR green]', values['CalibrationHealth'])
    def test_manual_entry_requires_consent_and_has_no_universal_default(self):
        self.status.pop('timing')
        self.answers(['30'])
        self.dialog.yesno.return_value = True
        client.open_manual_dialog()
        self.numeric.assert_called_once_with('service-CoreELEC-Ethernet-Numeric.xml',
            'addon-path', 'Default', heading=33688, kind=0, default='', minimum=0, maximum=31)
        self.request.assert_called_with('manual', index=30, consent=True)
        self.progress.assert_called_once()
        self.dialog.select.assert_not_called()

    def test_extended_manual_entry_uses_advertised_driver_range(self):
        self.status.update(max_index=63, timing={'index': 39, 'factory': False, 'state': 'applied'})
        self.answers(['63'])
        self.dialog.yesno.return_value = True
        client.open_manual_dialog()
        self.numeric.assert_called_once_with('service-CoreELEC-Ethernet-Numeric.xml',
            'addon-path', 'Default', heading=33816, kind=0, default='39', minimum=0, maximum=63)
        self.request.assert_called_with('manual', index=63, consent=True)
        self.progress.assert_called_once()

    def test_manual_cancel_and_declined_warning_make_no_change(self):
        for answer in (None, '30'):
            with self.subTest(answer=answer):
                self.request.reset_mock()
                self.answers([answer])
                self.dialog.yesno.return_value = False
                client.open_manual_dialog()
                self.request.assert_called_once_with('status')
        self.progress.assert_not_called()

    def test_manual_profile_never_displays_old_measured_speed(self):
        self.status['profile'].update(kind='manual_unverified', configured_index=30)
        self.status['last_verification'] = {'send_bps':940_000_000,'receive_bps':940_000_000}
        rows = client.row_values(self.status)
        self.assertIn('33753', client.timing_values(self.status)[1])
        self.assertNotIn('Mbps', client.timing_values(self.status)[1])
        self.assertNotIn('[COLOR green]', rows['CalibrationHealth'])

    def test_manual_numeric_range_includes_zero_but_not_32(self):
        for text, accepted in (('0', True), ('31', True), ('32', False)):
            entry = NumericEntry(heading=33688,kind=0,default=text,minimum=0,maximum=31)
            entry.getControl = mock.Mock()
            entry.close = mock.Mock()
            entry.confirm()
            self.assertEqual(entry.result, text if accepted else None)
            if not accepted:
                entry.onClick(24)
                self.assertIsNone(entry.result)

    def test_manual_unsupported_busy_and_invalid_index_do_not_mutate(self):
        for change in ({'supported':False},{'busy':True}):
            self.status.update(change)
            client.open_manual_dialog()
            self.status.update(supported=True,busy=False)
        self.numeric.assert_not_called()
        self.progress.reset_mock()
        self.answers(['32'])
        client.open_manual_dialog()
        self.request.assert_called_with('status')
        self.dialog.yesno.assert_not_called()
        self.progress.assert_not_called()

    def test_manual_tolerates_missing_timing(self):
        self.status['timing'] = None
        self.status['profile']['index'] = 7
        mock.patch.object(client, 'prompt', return_value=None).start()
        client.open_manual_dialog()
        self.assertEqual(client.prompt.call_args.args[2], '7')
        self.dialog.ok.assert_not_called()

    def test_manual_default_is_current_index_including_zero(self):
        self.status['profile']['index']=0
        self.status['timing']['index']=0
        client.open_manual_dialog()
        self.assertEqual(self.numeric.call_args.kwargs['default'],'0')
        self.request.assert_called_once_with('status')

    def test_manual_success_is_explicitly_unverified(self):
        self.progress_patcher.stop()
        self.request.return_value={'phase':'manually_set','index':30,'busy':False}
        monitor=mock.Mock()
        monitor.abortRequested.return_value=False
        with mock.patch.object(client.xbmcgui,'DialogProgress',create=True), \
                mock.patch.object(client.xbmc,'Monitor',return_value=monitor,create=True):
            client.progress()
        self.dialog.ok.assert_called_with('33620','33692 30')

    def test_unsupported_adapter_does_not_offer_a_scan(self):
        self.status['supported'] = False
        client.open_menu()
        self.dialog.select.assert_not_called()
        self.request.assert_called_once_with('status')

    def test_reduced_margin_is_separate_from_measured_health(self):
        self.status['health']['state'] = 'healthy'
        self.status['profile']['margin'] = 'reduced'
        rows = client.row_values(self.status)
        self.assertIn('[COLOR green]', rows['CalibrationHealth'])
        self.assertIn('33650', client.timing_values(self.status)[1])
        self.assertNotIn('33650', rows['CalibrationHealth'])

    def test_fix_menu_defaults_to_automatic_and_still_offers_a_movie(self):
        self.menu()
        client.open_menu()
        self.dialog.select.assert_called_once_with(
            '33620', ['33792', '33793', '33794', '33637', '33638', '33686'], preselect=0)
        self.request.assert_called_once_with('status')
        with self.english():
            self.assertEqual(client.oe._(33792), 'Fix Ethernet automatically (internet)')
            self.assertEqual(client.oe._(33793), 'Test with a movie on your network')
        fix = mock.patch.object(client, 'open_dialog').start()
        self.menu(1)
        client.open_menu()
        fix.assert_called_once_with()

    def test_every_option_returns_to_the_fix_list_and_only_back_exits(self):
        self.dialog.yesnocustom.return_value = 0
        flows = {1: mock.patch.object(client, 'open_dialog').start(),
                 5: mock.patch.object(client, 'open_manual_dialog').start()}
        self.dialog.yesno.return_value = False
        self.answers([None])
        self.menu(0, 1, 2, 3, 4, 5)
        client.open_menu()
        self.assertEqual([call.kwargs['preselect'] for call in self.dialog.select.call_args_list],
                         [0, 0, 1, 2, 3, 4, 5])
        for flow in flows.values():
            flow.assert_called_once_with()
        self.progress.assert_not_called()

    def test_finished_and_failed_actions_return_to_the_fix_list(self):
        self.dialog.yesno.return_value = True
        self.menu(3)
        client.open_menu()
        self.request.assert_any_call('restore')
        self.progress.assert_called_once_with(control=True)
        self.assertEqual(self.dialog.select.call_count, 2)
        self.request.side_effect = [self.status, OSError('boom'), self.status]
        self.menu(4)
        client.open_menu()
        self.dialog.ok.assert_called_once_with('33620', 'boom')
        self.assertEqual(self.dialog.select.call_count, 4)

    def test_menu_exits_when_a_test_is_still_running_after_progress(self):
        self.status['busy'] = True
        client.open_menu()
        self.progress.assert_called_once_with()
        self.dialog.select.assert_not_called()

    def test_restore_and_factory_need_confirmation_and_wait_for_completion(self):
        for choice, action in ((3, 'restore'), (4, 'clear')):
            with self.subTest(action=action):
                self.request.reset_mock()
                self.progress.reset_mock()
                self.menu(choice)
                self.dialog.yesno.return_value = False
                client.open_menu()
                self.assertEqual({call.args for call in self.request.call_args_list}, {('status',)})
                self.dialog.yesno.return_value = True
                self.menu(choice)
                client.open_menu()
                self.dialog.yesno.assert_called_with('33620', '33639')
                self.request.assert_any_call(action)
                self.progress.assert_called_once()
        tools.notification.assert_not_called()

    def test_manual_is_available_inside_the_fix_menu(self):
        self.menu(5)
        self.dialog.yesno.return_value = True
        self.answers(['0'])
        client.open_menu()
        self.request.assert_any_call('manual', index=0, consent=True)
        self.assertFalse(any(call.args[0] == 'start' for call in self.request.call_args_list))

    def test_iperf_lan_address_starts_full_test_and_is_remembered(self):
        self.menu(2)
        self.dialog.yesno.return_value = True
        self.answers(['192.168.2.79', '5201'])
        with mock.patch.object(client.xbmc, 'Keyboard') as keyboard:
            client.open_menu()
        keyboard.assert_not_called()
        self.assertEqual(self.numeric.call_args_list, [
            mock.call('service-CoreELEC-Ethernet-Numeric.xml', 'addon-path', 'Default',
                      heading=33644, kind=3, default='0.0.0.0'),
            mock.call('service-CoreELEC-Ethernet-Numeric.xml', 'addon-path', 'Default',
                      heading=33645, kind=0, default='5201')])
        self.dialog.yesno.assert_called_once_with('33620', '33667')
        self.request.assert_any_call('start', address='192.168.2.79', port=5201,
                                        public=False, consent=False)
        self.progress.assert_called_once()
        self.answers([None])
        self.menu(2)
        client.open_menu()
        self.assertEqual(self.numeric.call_args.kwargs['default'], '192.168.2.79')

    def test_iperf_internet_address_needs_consent_before_any_traffic(self):
        self.menu(2)
        self.dialog.yesno.return_value = False
        self.answers(['1.1.1.1', '5202'])
        client.open_menu()
        self.dialog.yesno.assert_called_once_with('33620', '33643')
        self.assertEqual({call.args for call in self.request.call_args_list}, {('status',)})
        self.assertEqual(self.settings, {})
        self.dialog.yesno.return_value = True
        self.answers(['1.1.1.1', '5202'])
        self.menu(2)
        client.open_menu()
        self.request.assert_any_call('start', address='1.1.1.1', port=5202,
                                        public=True, consent=True)
        self.progress.assert_called_once()

    def test_back_cancels_each_iperf_prompt(self):
        for answers in ([None], ['192.168.2.79', None]):
            with self.subTest(answers=answers):
                self.request.reset_mock()
                self.menu(2)
                self.answers(answers)
                client.open_menu()
                self.assertEqual({call.args for call in self.request.call_args_list}, {('status',)})
        self.dialog.yesno.assert_not_called()
        self.progress.assert_not_called()

    def test_automatic_requires_start_even_after_more_info(self):
        pause = mock.patch.object(client, 'pause_playback').start()
        self.menu(0, 0)
        self.dialog.yesnocustom.side_effect = [2, 0, -1]
        client.open_menu()
        self.dialog.textviewer.assert_called_once_with('33620', '33669')
        self.dialog.yesnocustom.assert_called_with('33620', '33668', '33763', '33781', '33762')
        self.assertEqual({call.args for call in self.request.call_args_list}, {('status',)})
        self.progress.assert_not_called()
        pause.assert_not_called()

    def test_automatic_needs_no_address_or_share_and_starts_only_once(self):
        pause = mock.patch.object(client, 'pause_playback').start()
        self.menu(0)
        self.dialog.yesnocustom.return_value = 1
        with mock.patch.object(client, 'open_dialog') as share:
            client.open_menu()
        self.assertEqual(self.request.call_args_list, [
            mock.call('status'), mock.call('start', backend='cloudflare_https', public=True, consent=True),
            mock.call('status')])
        self.numeric.assert_not_called()
        share.assert_not_called()
        pause.assert_called_once_with()
        self.progress.assert_called_once_with()

    def test_dialog_text_is_short(self):
        source = (Path(__file__).resolve().parents[1] /
                  'language/resource.language.en_gb/strings.po').read_text()
        for number in (33639, 33643, 33667, 33668, 33687, 33761, 33780):
            text = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % number, source).group(1)
            lines = text.split('[CR]')
            self.assertLessEqual(len(lines), 2, number)
            self.assertTrue(all(len(line) <= 70 for line in lines), number)
        self.assertIn('Cloudflare will see your IP address', source)
        self.assertNotIn('Advanced Ethernet options', source)

    def test_last_verified_speeds_do_not_certify_changed_live_link(self):
        self.status.update(health={'state': 'link_down'},
                           last_verification={'send_bps': 939_000_000, 'receive_bps': 941_000_000})
        rows = client.row_values(self.status)
        self.assertNotIn('green', rows['CalibrationHealth'])
        with self.english():
            self.assertIn('Upload: 939 Mbps. Download: 941 Mbps.', client.timing_values(self.status)[1])
        self.status['health']['state'] = 'insufficient_traffic'
        with self.english():
            self.assertIn('Upload: 939 Mbps. Download: 941 Mbps.', client.timing_values(self.status)[1])

    def test_refresh_updates_existing_rows_without_rebuilding_or_moving_selection(self):
        window = mock.Mock()
        health, profile = mock.Mock(), mock.Mock()
        window.calibration_rows = {'CalibrationHealth': health, 'CalibrationTiming': profile}
        window.calibration_positions = {}
        self.status['health']['state'] = 'corruption'
        client.refresh_rows(window)
        health.setProperty.assert_called_with('value', '[COLOR red]33622[/COLOR]')
        health.getProperty.assert_not_called()
        window.getControl.assert_not_called()

    def test_refresh_discards_response_after_page_rebuild(self):
        old = mock.Mock()
        window = types.SimpleNamespace(calibration_rows={'CalibrationHealth': old}, calibration_positions={})
        def rebuild(**kwargs):
            window.calibration_rows = {}
            return {'CalibrationHealth': 'new status'}, 'new help'
        with mock.patch.object(client, 'menu_status', side_effect=rebuild):
            client.refresh_rows(window)
        old.setProperty.assert_not_called()

    def test_empty_page_does_not_read_native_items_or_fetch_status(self):
        window = mock.Mock(calibration_rows={})
        client.refresh_rows(window)
        self.request.assert_not_called()
        window.getControl.assert_not_called()

    def test_menu_retains_constructed_status_items_and_clears_them_on_rebuild(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/oeWindows.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                   node.name == 'mainWindow')
        methods = [node for node in cls.body if isinstance(node, ast.FunctionDef) and
                   node.name in ('build_menu', 'addConfigItem')]
        namespace = {'xbmcgui': mock.Mock(), 'lang_str': ''}
        namespace['xbmcgui'].ListItem.side_effect = lambda **kwargs: mock.Mock()
        exec(compile(ast.Module(body=methods, type_ignores=[]), '<owned-menu>', 'exec'), namespace)
        window = types.SimpleNamespace(calibration_rows={}, getControl=mock.Mock(),
                                       oe=types.SimpleNamespace(_=str, dbg_log=mock.Mock()))
        window.getControl.return_value.size.side_effect = lambda: len(
            window.getControl.return_value.addItem.call_args_list)
        window.addConfigItem = types.MethodType(namespace['addConfigItem'], window)
        entries = ('CalibrationHealth', 'CalibrationTiming')
        settings = {entry: {'order': index, 'value': '', 'type': 'status', 'action': '',
                            'name': entry} for index, entry in enumerate(entries)}
        namespace['build_menu'](window, {'ethernet': {'order': 0, 'name': 1, 'settings': settings}})
        self.assertEqual(set(window.calibration_rows), set(entries))
        added = [call.args[0] for call in window.getControl.return_value.addItem.call_args_list]
        self.assertTrue(all(item in added for item in window.calibration_rows.values()))
        namespace['build_menu'](window, {'updates': {'order': 0, 'name': 2, 'settings': {}}})
        self.assertEqual(window.calibration_rows, {})
        self.assertEqual(window.calibration_positions, {})
        window.getControl.return_value.getListItem.assert_not_called()

    def test_notification_toggle_round_trips_the_existing_opt_out(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/modules/connman.py').read_text())
        module = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                      node.name == 'connman')
        methods = [node for node in module.body if isinstance(node, ast.FunctionDef) and
                   node.name in ('menu_loader', 'set_calibration_notifications')]
        dbus = mock.Mock(PATH_TECH_ETHERNET='wired', PATH_TECH_WIFI='wifi')
        dbus.manager_get_technologies.return_value = [('wired', {})]
        namespace = {'oe': oe, 'log': log, 'ethernet_calibration': client, 'dbus_connman': dbus}
        exec(compile(ast.Module(body=methods, type_ignores=[]), '<connman>', 'exec'), namespace)
        rows = {key: {} for key in ('CalibrationHealth', 'CalibrationTiming', 'Calibration',
                                    'CalibrationNotifications')}
        menu = types.SimpleNamespace(struct={'wired': {'settings': rows}, 'wifi': {},
                                             'Timeservers': {'settings': {}}})
        saved = {}
        toggle = rows['CalibrationNotifications']
        with mock.patch.object(oe, 'winOeMain', create=True), \
                mock.patch.object(oe, 'read_setting', create=True, side_effect=lambda *k: saved.get(k)), \
                mock.patch.object(oe, 'write_setting', create=True,
                                  side_effect=lambda m, k, v: saved.__setitem__((m, k), v)):
            def reload_menu():
                namespace['menu_loader'](menu, menuItem=mock.Mock())
                return toggle['value']

            self.assertEqual(reload_menu(), '1')
            self.assertEqual(saved, {})
            saved['ethernet', 'calibration_prompt'] = 'never'
            self.assertEqual(reload_menu(), '0')
            for value, expected in (('1', 'ask'), ('0', 'never')):
                item = mock.Mock()
                item.getProperty.side_effect = {'value': value}.__getitem__
                namespace['set_calibration_notifications'](menu, listItem=item)
                self.assertEqual(saved, {('ethernet', 'calibration_prompt'): expected})
                self.assertEqual(reload_menu(), value)
                self.assertNotIn('hidden', toggle)
            self.status['supported'] = False
            reload_menu()
            self.assertEqual(toggle['hidden'], 'true')
            dbus.technology_set_powered.assert_not_called()

    def test_polling_is_scoped_to_visible_network_settings(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/modules/connman.py').read_text())
        module = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                      node.name == 'connman')
        method = next(node for node in module.body if isinstance(node, ast.FunctionDef) and
                      node.name == 'refresh_calibration')
        namespace = {'oe': oe, 'log': log, 'ethernet_calibration': client}
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<connman>', 'exec'), namespace)
        window = mock.Mock(visible=True)
        with mock.patch.object(oe, 'winOeMain', window, create=True), \
                mock.patch.object(client, 'refresh_rows') as refresh:
            for rows, visible, expected in (
                    ({'CalibrationHealth': mock.Mock()}, True, True),
                    ({}, True, False), ({'CalibrationHealth': mock.Mock()}, False, False)):
                window.calibration_rows = rows
                window.visible = visible
                stop = mock.Mock()
                stop.wait.side_effect = [False, True]
                namespace['refresh_calibration'](types.SimpleNamespace(
                    visible=True), stop)
                self.assertEqual(refresh.called, expected)
                window.getControl.assert_not_called()
                refresh.reset_mock()

    def test_rapid_reopen_replaces_worker_committed_to_exit(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/modules/connman.py').read_text())
        module = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                      node.name == 'connman')
        methods = [node for node in module.body if isinstance(node, ast.FunctionDef) and
                   node.name in ('do_init', 'refresh_calibration', 'exit')]
        stops = []
        class PausedStop:
            def __init__(self):
                self.event = threading.Event()
                self.observed = threading.Event()
                self.release = threading.Event()
                stops.append(self)
            def set(self):
                self.event.set()
            def clear(self):
                self.event.clear()
            def is_set(self):
                return self.event.is_set()
            def wait(self, timeout):
                stopped = self.event.wait(timeout)
                if stopped:
                    self.observed.set()
                    self.release.wait(5)
                return stopped
        namespace = {'oe': oe, 'log': log, 'ethernet_calibration': client,
                     'threading': types.SimpleNamespace(Thread=threading.Thread, Event=PausedStop)}
        exec(compile(ast.Module(body=methods, type_ignores=[]), '<connman>', 'exec'), namespace)
        worker = types.SimpleNamespace(visible=False, calibration_lock=threading.Lock(),
                                       calibration_stop=PausedStop(), calibration_thread=None,
                                       clear_list=mock.Mock())
        worker.refresh_calibration = types.MethodType(namespace['refresh_calibration'], worker)
        threads = []
        try:
            namespace['do_init'](worker)
            old_thread, old_stop = worker.calibration_thread, worker.calibration_stop
            threads.append(old_thread)
            namespace['exit'](worker)
            self.assertTrue(old_stop.observed.wait(2), 'Old worker did not observe stop')
            self.assertTrue(old_thread.is_alive())
            namespace['do_init'](worker)
            threads.append(worker.calibration_thread)
            self.assertIsNot(worker.calibration_thread, old_thread)
            self.assertIsNot(worker.calibration_stop, old_stop)
            self.assertTrue(old_stop.is_set())
            self.assertTrue(worker.calibration_thread.is_alive())
        finally:
            namespace['exit'](worker)
            for stop in stops:
                stop.set()
                stop.release.set()
            for thread in threads:
                thread.join(2)
        self.assertFalse(any(thread.is_alive() for thread in threads))

    def test_stopped_worker_does_not_publish_delayed_status_reply(self):
        item = mock.Mock()
        window = types.SimpleNamespace(calibration_rows={'CalibrationHealth': item})
        stop = threading.Event()
        fetched, release = threading.Event(), threading.Event()
        def delayed(**kwargs):
            fetched.set()
            self.assertTrue(release.wait(3))
            return {'CalibrationHealth': 'obsolete'}, 'obsolete help'
        with mock.patch.object(client, 'menu_status', side_effect=delayed):
            thread = threading.Thread(target=client.refresh_rows, args=(window, stop))
            thread.start()
            try:
                self.assertTrue(fetched.wait(2))
                stop.set()
            finally:
                release.set()
                thread.join(2)
        self.assertFalse(thread.is_alive())
        item.setProperty.assert_not_called()

    def test_async_reset_cancel_does_not_claim_to_cancel_committed_driver_change(self):
        self.progress_patcher.stop()
        progress_dialog = mock.Mock()
        progress_dialog.iscanceled.return_value = True
        monitor = mock.Mock()
        monitor.abortRequested.return_value = False
        monitor.waitForAbort.return_value = False
        self.request.side_effect = [
            {'phase': 'clearing', 'busy': True}, {'phase': 'cleared', 'busy': False}]
        with mock.patch.object(client.xbmcgui, 'DialogProgress', return_value=progress_dialog,
                               create=True), \
                mock.patch.object(client.xbmc, 'Monitor', return_value=monitor, create=True):
            client.progress()
        self.assertEqual(self.request.call_args_list, [mock.call('status'), mock.call('status')])
        self.dialog.ok.assert_called_with('33620', '33657')

    def test_public_result_does_not_claim_calibration_was_saved(self):
        self.progress_patcher.stop()
        self.request.return_value = {
            'phase': 'diagnostic_complete', 'busy': False,
            'diagnostic': {'state': 'no_errors', 'saved': False, 'gigabit_verified': False}}
        monitor = mock.Mock()
        monitor.abortRequested.return_value = False
        with mock.patch.object(client.xbmcgui, 'DialogProgress', create=True), \
                mock.patch.object(client.xbmc, 'Monitor', return_value=monitor, create=True):
            client.progress()
        self.dialog.ok.assert_called_with('33620', '33664')

    def english(self):
        import json
        import re
        text = (Path(__file__).resolve().parents[1] /
                'language/resource.language.en_gb/strings.po').read_text(encoding='utf-8')
        strings = {int(number): json.loads('"' + value + '"')
                   for number, value in re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', text)}
        return mock.patch.object(client.oe, '_', side_effect=lambda number: strings[number])

    def test_actual_public_pass_and_saved_messages_lead_with_unambiguous_success(self):
        with self.english():
            checked = client.result_message({'phase': 'diagnostic_complete',
                      'diagnostic': {'state': 'no_errors', 'saved': False}})
            self.assertTrue(checked.startswith('Test passed.'))
            self.assertIn('no new calibration was saved', checked)
            self.assertIn('Gigabit speed not measured', checked)
            saved = client.result_message({'phase': 'public_complete', 'traffic_backend': 'iperf3'})
            self.assertTrue(saved.startswith('Calibration saved.'))
            self.assertIn('Gigabit speed not measured', saved)
            self.assertNotIn('error checks', saved.lower())

    def test_actual_current_factory_and_saved_manual_indices_are_distinct(self):
        self.status.update(timing={'factory': True, 'index': 0, 'state': 'pending'})
        self.status['profile'].update(kind='manual_unverified', configured_index=31, state='inactive')
        with self.english():
            rows = client.row_values(self.status)
            self.assertEqual(rows['CalibrationTiming'], 'Timing not yet applied')
            info = client.timing_values(self.status)[1]
            self.assertIn('Factory (index 0)', info)
            self.assertIn('Saved timing: index 31.', info)
            self.assertIn('Set manually. Not verified', info)
            self.assertNotIn('green', rows['CalibrationHealth'])
            self.status['timing'].update(factory=False, index=31, state='failed')
            self.assertEqual(client.row_values(self.status)['CalibrationTiming'], 'Timing could not be applied')

    def test_extended_timing_status_displays_saved_index(self):
        self.status.update(max_index=63, timing={'factory': False, 'index': 39, 'state': 'applied'})
        self.status['profile'].update(configured_index=39, state='applied')
        with self.english():
            self.assertEqual(client.row_values(self.status)['CalibrationTiming'], 'Index 39 - Saved')

    def test_compact_timing_exact_applied_saved_factory_and_temporary_states(self):
        cases = [
            (False, 30, 'applied', 'applied', 30, 'Index 30 - Saved'),
            (False, 12, 'applied', 'inactive', 30, 'Index 12 - Saved: 30'),
            (True, 0, 'applied', 'inactive', 30, 'Factory - Index 0 - Saved: 30'),
            (True, 0, 'applied', 'not_saved', None, 'Factory - Index 0'),
            (False, 0, 'applied', 'not_saved', None, 'Index 0 - Not saved'),
            (False, 12, 'temporary', 'inactive', 30, 'Index 12 - Temporary'),
            (False, 30, 'pending', 'pending', 30, 'Timing not yet applied'),
            (False, 30, 'failed', 'pending', 30, 'Timing could not be applied'),
            (False, 30, 'applied', 'inactive', None, 'Index 30 - Saved timing unavailable'),
        ]
        with self.english():
            for factory, index, state, profile_state, saved, expected in cases:
                with self.subTest(expected=expected):
                    self.status['timing'] = dict(factory=factory, index=index, state=state)
                    self.status['profile'] = dict(state=profile_state, kind='manual_unverified')
                    if saved is not None:
                        self.status['profile']['configured_index'] = saved
                    value, info = client.timing_values(self.status)
                    self.assertEqual(value, expected)
                    self.assertNotIn('\n', value)
                    self.assertNotIn('green', value)
                    if saved is not None:
                        self.assertIn('Saved timing: index %d.' % saved, info)
                        self.assertIn('Not verified for packet errors or gigabit speed', info)
                    if state in ('pending', 'failed', 'temporary'):
                        self.assertNotIn('The saved timing is in use.', info)
                    self.assertEqual(set(client.row_values(self.status)),
                                     {'CalibrationHealth', 'CalibrationTiming'})

    def test_busy_missing_status_and_invalid_saved_values_do_not_invent_applied_timing(self):
        with self.english():
            self.status.update(busy=True)
            self.status.pop('timing')
            self.status['profile'] = {'state': 'not_saved'}
            values, info = client.menu_status(with_help=True)
            self.assertEqual(values['CalibrationTiming'], 'Operation in progress')
            self.assertIn('unavailable during this operation', info)
            self.assertNotIn('Index', values['CalibrationTiming'])
            self.status.update(busy=False, supported=False)
            self.assertEqual(client.row_values(self.status)['CalibrationTiming'],
                             client.oe._(33626))
            self.status.update(supported=True, timing={'factory': False, 'index': 30, 'state': 'applied'})
            for invalid in (True, 32, '30'):
                self.status['profile']['configured_index'] = invalid
                values, info = client.menu_status(with_help=True)
                self.assertEqual(values['CalibrationTiming'], 'Ethernet status unavailable')
                self.assertEqual(info, 'Ethernet status unavailable')
            self.request.side_effect = OSError('offline')
            values, info = client.menu_status(with_help=True)
            self.assertEqual(set(values), {'CalibrationHealth', 'CalibrationTiming'})
            self.assertEqual(info, 'Ethernet status unavailable')

    def test_compact_help_retains_evidence_without_certifying_current_health(self):
        with self.english():
            self.status['last_verification'] = {
                'kind': 'lan_gigabit', 'index': 30, 'send_bps': 939_000_000, 'receive_bps': 941_000_000}
            self.status['health']['state'] = 'insufficient_traffic'
            for kind, backend, evidence in (
                    ('lan_gigabit', '', 'Upload: 939 Mbps. Download: 941 Mbps.'),
                    ('manual_unverified', '', 'Not verified for packet errors or gigabit speed.'),
                    ('public_error_checked', 'iperf3', 'public iPerf packet checks passed'),
                    ('public_error_checked', 'cloudflare_https_experimental', 'Cloudflare HTTPS packet checks'),
                    ('public_error_checked', 'cloudflare_https', 'Cloudflare HTTPS packet checks')):
                self.status['profile'].update(kind=kind, traffic_backend=backend, margin='reduced')
                value, info = client.timing_values(self.status)
                self.assertEqual(value, 'Index 30 - Saved')
                self.assertIn(evidence, info)
                self.assertIn('not current Ethernet health', info)
                self.assertIn(client.oe._(33650), info)
                self.assertNotIn('green', client.row_values(self.status)['CalibrationHealth'])
                if kind != 'lan_gigabit':
                    self.assertNotIn('939', info)
                if kind == 'public_error_checked':
                    self.assertIn('Gigabit speed not measured.', info)
            self.status['profile']['kind'] = 'lan_gigabit'
            self.status['last_verification']['index'] = 31
            self.assertNotIn('939', client.timing_values(self.status)[1])

    def test_focused_help_refresh_uses_owned_items_and_does_not_move_selection(self):
        item = mock.Mock()
        control = mock.Mock()
        control.getSelectedPosition.return_value = 2
        window = mock.Mock(visible=True, calibration_rows={'CalibrationTiming': item},
                           calibration_positions={'CalibrationTiming': (1100, 2)})
        window.getFocusId.return_value = 1100
        window.getControl.return_value = control
        with self.english():
            client.refresh_rows(window)
            info = client.timing_values(self.status)[1]
        item.setProperty.assert_any_call('InfoText', info)
        window.setProperty.assert_called_once_with('InfoText', info)
        item.getProperty.assert_not_called()
        control.getSelectedItem.assert_not_called()
        control.getListItem.assert_not_called()
        control.selectItem.assert_not_called()
        window.build_menu.assert_not_called()
        window.setProperty.reset_mock()
        control.getSelectedPosition.return_value = 3
        client.refresh_rows(window)
        window.setProperty.assert_not_called()
        window.getFocusId.return_value = 1000
        client.refresh_rows(window)
        window.setProperty.assert_not_called()

    def test_timing_focus_navigation_and_ok_use_the_retained_item(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/oeWindows.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'mainWindow')
        methods = [node for node in cls.body if isinstance(node, ast.FunctionDef) and
                   node.name in ('calibration_item', 'onFocus', 'onAction', 'onClick')]
        namespace = {}
        exec(compile(ast.Module(body=methods, type_ignores=[]), '<owned-focus>', 'exec'), namespace)
        item, control = mock.Mock(), mock.Mock()
        item.getProperty.side_effect = lambda key: {'typ': 'label', 'action': '', 'InfoText': 'fresh evidence'}.get(key, '')
        control.getSelectedPosition.return_value = 2
        window = mock.Mock(buttons={}, guiLists=[1000, 1100], guiMenList=1000, guiList=1100,
                           lastGuiList=-1, lastMenu=2, calibration_rows={'CalibrationTiming': item},
                           calibration_positions={'CalibrationTiming': (1100, 2)})
        window.oe.CANCEL = []
        window.getFocusId.return_value = 1100
        window.getControl.return_value = control
        window.calibration_item = types.MethodType(namespace['calibration_item'], window)
        namespace['onFocus'](window, 1100)
        window.setProperty.assert_called_with('InfoText', 'fresh evidence')
        window.lastGuiList = -1
        action = mock.Mock()
        action.getId.return_value = 3
        namespace['onAction'](window, action)
        window.setProperty.assert_called_with('InfoText', 'fresh evidence')
        control.selectItem.reset_mock()
        namespace['onClick'](window, 1100)
        self.assertEqual(window.lastMenu, 2)
        control.selectItem.assert_not_called()
        control.getSelectedItem.assert_not_called()
        control.getListItem.assert_not_called()
        window.onFocus.assert_not_called()

    def test_receive_progress_shows_round_exact_payload_and_elapsed_without_eta(self):
        with self.english():
            percent, message = client.progress_values({
                'phase': 'public_verifying', 'candidate': 30, 'verification_round': 2,
                'verification_rounds': 2, 'activity': 'receiving',
                'received_bytes': 12_500_000, 'target_bytes': 25_000_000,
                'traffic_seconds': 10, 'traffic_target_seconds': 20,
                'elapsed_seconds': 91, 'server': 'speed.cloudflare.com'})
        self.assertEqual(percent, 50)
        self.assertIn('Round 2 of 2', message)
        self.assertIn('Index 30', message)
        self.assertIn('Received 12.5 / 25.0 MB of application payload', message)
        self.assertIn('Elapsed: 1:31', message)
        self.assertLessEqual(len(message.splitlines()), 4)
        self.assertNotIn('ETA', message)

    def test_live_recovery_updates_countdown_then_cancel_waits_for_restoration(self):
        self.progress_patcher.stop()
        progress_dialog = mock.Mock()
        progress_dialog.iscanceled.side_effect = [False, True]
        monitor = mock.Mock()
        monitor.abortRequested.return_value = False
        monitor.waitForAbort.return_value = False
        states = iter([
            {'busy': True, 'phase': 'public_recovering', 'candidate': 7, 'activity': 'reconnecting',
             'recovery_remaining_seconds': 19, 'elapsed_seconds': 31},
            {'busy': True, 'phase': 'public_recovering', 'candidate': 7, 'activity': 'reconnecting',
             'recovery_remaining_seconds': 16, 'elapsed_seconds': 34},
            {'busy': False, 'phase': 'cancelled'}])
        self.request.side_effect = lambda action, **kwargs: next(states) if action == 'status' else {
            'cancel_requested': True}
        order = mock.Mock()
        order.attach_mock(progress_dialog.close, 'close')
        order.attach_mock(self.dialog.ok, 'result')
        with self.english(), \
                mock.patch.object(client.xbmcgui, 'DialogProgress', return_value=progress_dialog, create=True), \
                mock.patch.object(client.xbmc, 'Monitor', return_value=monitor, create=True):
            client.progress()
        first, second = [call.args[1] for call in progress_dialog.update.call_args_list]
        self.assertIn('19 seconds remaining', first)
        self.assertIn('Cancelling; restoring previous timing', second)
        self.assertIn('Elapsed: 0:34', second)
        self.assertEqual(sum(call.args[0] == 'cancel' for call in self.request.call_args_list), 1)
        self.assertEqual([call[0] for call in order.mock_calls], ['close', 'result'])
        self.assertIn('saved calibration unchanged', self.dialog.ok.call_args.args[1])

    def test_failure_inconclusive_corruption_and_cancel_never_read_as_success(self):
        with self.english():
            for phase in ('failed', 'inconclusive', 'corruption', 'cancelled'):
                message = client.result_message({'phase': phase, 'error': 'fixture detail'})
                self.assertFalse(message.startswith(('Test passed', 'Calibration saved')))
            failed = client.result_message({'phase': 'failed', 'error': 'restore failed'})
            self.assertIn('Check the timing status', failed)
            self.assertIn('restore failed', failed)

    def entry(self, kind=3, default='0.0.0.0'):
        entry = NumericEntry(heading=33644, kind=kind, default=default)
        entry.getControl = mock.Mock()
        entry.close = mock.Mock()
        return entry

    def test_visible_cancel_and_back_both_discard_ip_and_port_entry(self):
        source = ET.parse(Path(__file__).resolve().parents[1] /
                          'skins/Default/1080i/service-CoreELEC-Ethernet-Numeric.xml')
        cancel = source.find('.//control[@id="24"]')
        self.assertEqual(cancel.findtext('label'), '$LOCALIZE[222]')
        self.assertIsNone(cancel.find('visible'))
        for kind, default in ((3, '0.0.0.0'), (0, '5201')):
            for visible in (True, False):
                entry = self.entry(kind, default)
                entry.number(1)
                if visible:
                    entry.onClick(24)
                else:
                    entry.onAction(mock.Mock(getId=mock.Mock(return_value=92)))
                self.assertIsNone(entry.result)
                entry.close.assert_called_once()

    def test_numeric_ip_octets_previous_next_and_delete(self):
        entry = self.entry()
        for index, value in enumerate(('192', '168', '2', '79')):
            for digit in value:
                entry.onClick(10 + int(digit))
            if index < 3:
                entry.onClick(22)
        entry.onClick(23)
        entry.onClick(19)
        entry.onClick(21)
        self.assertEqual(entry.result, '192.168.2.79')
        entry.close.assert_called_once()

    def test_invalid_numeric_values_stay_open_and_can_be_cancelled(self):
        entry = self.entry()
        entry.confirm()
        entry.close.assert_not_called()
        self.assertIsNone(entry.result)
        port = self.entry(0, '5201')
        for digit in '65536':
            port.number(int(digit))
        port.confirm()
        port.close.assert_not_called()
        port.getControl.return_value.setLabel.assert_called_with('33673')
        port.onClick(24)
        self.assertIsNone(port.result)

    def test_public_saved_profile_is_explicitly_not_a_gigabit_speed_result(self):
        self.status['profile']['kind'] = 'public_error_checked'
        self.status['last_verification'] = {'kind': 'public_error_checked'}
        rows = client.row_values(self.status)
        self.assertIn('33756', client.timing_values(self.status)[1])
        self.assertNotIn('[COLOR green]', rows['CalibrationHealth'])

    def test_public_repair_completion_displays_reduced_evidence_not_lan_success(self):
        self.progress_patcher.stop()
        self.request.return_value = {'phase': 'public_complete', 'busy': False}
        monitor = mock.Mock()
        monitor.abortRequested.return_value = False
        with mock.patch.object(client.xbmcgui, 'DialogProgress', create=True), \
                mock.patch.object(client.xbmc, 'Monitor', return_value=monitor, create=True):
            client.progress()
        self.dialog.ok.assert_called_with('33620', '33682')

    def click_handler(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] /
                          'src/resources/lib/oeWindows.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
                   node.name == 'mainWindow')
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and
                      node.name == 'onClick')
        namespace = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<oeWindows>', 'exec'), namespace)
        return namespace['onClick']

    def test_status_row_ok_preserves_focus_selection_and_loaded_menu(self):
        handler = self.click_handler()
        for entry in ('CalibrationHealth', 'CalibrationTiming'):
            with self.subTest(entry=entry):
                window = mock.Mock(buttons={}, guiLists=[1100], guiMenList=1000, lastMenu=2)
                item = window.getControl.return_value.getSelectedItem.return_value
                item.getProperty.side_effect = {'typ': 'label', 'action': '', 'entry': entry}.get
                window.calibration_item.return_value = item
                handler(window, 1100)
                self.assertEqual(window.lastMenu, 2)
                window.onFocus.assert_not_called()
                window.setFocusId.assert_not_called()
                window.getControl.return_value.selectItem.assert_not_called()
                window.emptyButtonLabels.assert_not_called()
                window.getControl.return_value.getSelectedItem.assert_not_called()

    def test_action_button_keeps_existing_execution_and_refresh(self):
        window = mock.Mock(buttons={}, guiLists=[1100], guiMenList=1000, lastMenu=2)
        window.calibration_item.return_value = None
        item = window.getControl.return_value.getSelectedItem.return_value
        item.getProperty.side_effect = {'typ': 'button', 'action': 'calibrate',
                                       'modul': 'connman'}.get
        module = mock.Mock()
        window.oe.dictModules = {'connman': module}
        self.click_handler()(window, 1100)
        module.calibrate.assert_called_once_with(listItem=item)
        window.onFocus.assert_called_once_with(1000)

    def test_service_failure_is_reported_not_treated_as_success(self):
        self.request.side_effect = OSError('socket unavailable')
        client.open_menu()
        self.dialog.ok.assert_called_once()
        self.progress.assert_not_called()


    def test_supported_adapter_without_link_keeps_factory_recovery(self):
        # Daemon reply for a rejected saved timing on an admin-down interface.
        self.status.update(
            health={'state': 'link_down'},
            timing={'factory': True, 'index': 0, 'state': 'failed'},
            application_error='The Ethernet chip adds its own receive delay, so saved timing 30 '
                              'was not used; the factory timing is active',
            adapter={'name': 'eth0', 'identity': 'id', 'gigabit_full': False, 'carrier': False,
                     'speed_mbps': None})
        self.assertIn('[COLOR red]33655', client.row_values(self.status)['CalibrationHealth'])
        self.dialog.yesno.return_value = True
        self.menu(1)
        client.open_menu()
        self.assertEqual(self.dialog.select.call_args_list[0],
                         mock.call('33620', ['33637', '33638', '33686'], preselect=0))
        self.request.assert_any_call('clear')
        self.progress.assert_called_once_with(control=True)
        self.dialog.ok.assert_not_called()

    def test_status_failure_still_offers_recovery_and_reports_once(self):
        def reply(action, **kwargs):
            if action == 'status':
                raise ValueError('carrier read failed')
            return {}
        self.request.side_effect = reply
        self.dialog.yesno.return_value = True
        self.menu(1)
        client.open_menu()
        self.dialog.ok.assert_called_once_with('33620', 'carrier read failed')
        self.assertEqual(self.dialog.select.call_args_list[0].args[1], ['33637', '33638', '33686'])
        self.request.assert_any_call('clear')
        self.assertEqual(self.dialog.select.call_count, 2)

    def test_missing_service_exits_and_hides_rows_quietly(self):
        self.request.side_effect = FileNotFoundError('no socket')
        client.open_menu()
        self.dialog.select.assert_not_called()
        log.log.reset_mock()
        self.assertFalse(client.rows_status()[2])
        self.assertEqual(log.log.call_args.args[1], log.DEBUG)
        self.request.side_effect = None
        self.assertTrue(client.rows_status()[2])
        self.status['supported'] = False
        self.assertFalse(client.rows_status()[2])

    def test_refresh_ignores_windows_without_calibration_rows(self):
        client.refresh_rows(types.SimpleNamespace(visible=True))
        self.request.assert_not_called()

    def test_lan_recalibration_of_the_same_timing_does_not_claim_a_save(self):
        self.assertEqual(client.result_message({'phase': 'complete', 'changed': False}), '33795')
        self.assertEqual(client.result_message({'phase': 'complete', 'changed': True}), '33646')

    def test_new_strings_are_translated_and_describe_in_place_switching(self):
        def read(name):
            text = (Path(__file__).resolve().parents[1] / 'language' / name /
                    'strings.po').read_text(encoding='utf-8')
            return {int(number): (msgid, msgstr) for number, msgid, msgstr in
                    re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"\nmsgstr "(.*)"', text)}
        english, german = read('resource.language.en_gb'), read('resource.language.de_de')
        # Every Ethernet calibration string, including ones added later, needs German.
        new = [number for number in english if number >= 33620]
        self.assertGreaterEqual(len(new), 155)
        for number in new:
            self.assertEqual(german[number][0], english[number][0], number)
            self.assertTrue(german[number][1], number)
            self.assertEqual(re.findall(r'%[a-z]', german[number][1]),
                             re.findall(r'%[a-z]', english[number][0]), number)
        self.assertIn('25 minutes', english[33761][0])
        for message, duration in ((33812, 5), (33814, 30)):
            for text in (english[message][0], german[message][1]):
                self.assertRegex(text, r'iperf3 -c SERVER -p PORT -R -t %d\b' % duration)
                self.assertIn('CRC', text)
        for text in (english[33813][0], german[33813][1]):
            self.assertNotIn('-R', text)
            self.assertIn('CRC', text)
        for number in (33639, 33643, 33667, 33723, 33764):
            self.assertNotIn('disconnect', english[number][0], number)
        self.assertNotIn('many times', english[33764][0])


    def test_manual_timing_stays_available_when_status_fails(self):
        def reply(action, **kwargs):
            if action == 'status':
                raise ValueError('carrier read failed')
            return {}
        self.request.side_effect = reply
        self.answers(['5'])
        self.dialog.yesno.return_value = True
        self.menu(2)
        client.open_menu()
        self.request.assert_any_call('manual', index=5, consent=True)
        self.progress.assert_called_once_with(control=True)
        self.assertEqual(self.numeric.call_args.kwargs['default'], '')

    def test_menu_preselects_the_last_choice_when_the_menu_changes(self):
        statuses = [dict(self.status, adapter={'carrier': True}),
                    dict(self.status, adapter={'carrier': False})]
        self.request.side_effect = lambda action, **kwargs: statuses.pop(0)
        self.dialog.yesno.return_value = False
        self.menu(4)
        client.open_menu()
        self.assertEqual(self.dialog.select.call_args_list[1],
                         mock.call('33620', ['33637', '33638', '33686'], preselect=1))

    def test_stale_service_socket_exits_menu_and_keeps_rows_quiet(self):
        self.request.side_effect = ConnectionRefusedError('refused')
        client.open_menu()
        self.dialog.ok.assert_called_once_with('33620', '33647')
        self.dialog.select.assert_not_called()
        log.log.reset_mock()
        self.assertTrue(client.rows_status()[2])
        self.assertEqual(log.log.call_args.args[1], log.DEBUG)


class Stat:
    sizes = {}

    def __init__(self, path):
        if path not in Stat.sizes:
            raise OSError('missing')
        self.size = Stat.sizes[path]

    def st_size(self):
        return self.size


class FixEthernetTests(unittest.TestCase):
    GB = 1_000_000_000

    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        self.home = {}
        window = mock.patch.object(client.xbmcgui, 'Window', create=True).start()
        window.return_value.getProperty.side_effect = lambda key: self.home.get(key, '')
        window.return_value.setProperty.side_effect = self.home.__setitem__
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = self.folder.name + '/'
        Stat.sizes = {}
        self.tree = {}
        for name, value in {'translatePath': lambda path: self.root + path.split('/', 3)[-1],
                            'Stat': Stat, 'exists': lambda path: path in Stat.sizes,
                            'listdir': self.listdir}.items():
            mock.patch.object(client.xbmcvfs, name, value, create=True).start()
        self.dialog = mock.Mock()
        self.dialog.select.return_value = 0
        mock.patch.object(client.xbmcgui, 'Dialog', return_value=self.dialog).start()
        mock.patch.object(client.xbmcgui, 'DialogProgress', create=True).start()
        client.xbmcgui.DialogProgress.return_value.iscanceled.return_value = False
        self.builtin = mock.patch.object(client.xbmc, 'executebuiltin', create=True).start()
        self.status = {'supported': True, 'busy': False}
        self.request = mock.patch.object(client, 'request', return_value=self.status).start()
        self.progress_patcher = mock.patch.object(client, 'progress')
        self.progress = self.progress_patcher.start()

    def listdir(self, folder):
        if folder not in self.tree:
            raise OSError('missing')
        return self.tree[folder]

    def database(self, name, rows):
        with closing(sqlite3.connect(self.root + name)) as db:
            db.execute('CREATE TABLE path (idPath INTEGER PRIMARY KEY, strPath TEXT)')
            db.execute('CREATE TABLE files (idFile INTEGER PRIMARY KEY, idPath INTEGER, '
                       'strFilename TEXT, lastPlayed TEXT)')
            for number, (folder, filename, played) in enumerate(rows):
                db.execute('INSERT INTO path VALUES (?, ?)', (number, folder))
                db.execute('INSERT INTO files VALUES (?, ?, ?, ?)', (number, number, filename, played))
            db.commit()

    def test_recent_network_file_of_one_gigabyte_is_chosen_read_only(self):
        self.database('MyVideos99.db', [('smb://nas/old/', 'stale.mkv', '2026-12-01 10:00:00')])
        self.database('MyVideos131.db', [
            ('/storage/videos/', 'local.mkv', '2026-12-02 12:00:00'),
            ('smb://nas/tv/', 'small.mkv', '2026-12-02 11:00:00'),
            ('smb://nas/tv/', 'stack://smb://nas/tv/a.mkv , smb://nas/tv/b.mkv', '2026-12-02 10:30:00'),
            ('nfs://nas/gone/', 'deleted.mkv', '2026-12-02 10:00:00'),
            ('smb://user:secret@nas/films/', 'big.mkv', '2026-12-01 09:00:00'),
            ('smb://nas/films/', 'never.mkv', None)])
        Stat.sizes = {'smb://nas/tv/small.mkv': 300 * 1024 ** 2, 'smb://nas/old/stale.mkv': 9 * self.GB,
                      'smb://user:secret@nas/films/big.mkv': 2 * self.GB}
        before = Path(self.root, 'MyVideos131.db').read_bytes()
        self.assertEqual(client.choose_file(), 'smb://user:secret@nas/films/big.mkv')
        self.assertEqual(Path(self.root, 'MyVideos131.db').read_bytes(), before)
        self.assertEqual(client.masked('smb://user:secret@nas/films/big.mkv'), 'smb://***@nas/films/big.mkv')

    def mount_table(self):
        data = r"""1 0 8:1 / / rw - ext4 /dev/sda1 rw
20 1 0:44 / /storage/TV\040Shows rw shared:4 - nfs4 nas:/tv rw,clientaddr=192.0.2.7,addr=192.0.2.11
21 20 8:2 / /storage/TV\040Shows/local rw - ext4 /dev/sda2 rw
22 1 0:45 / /storage/films rw - cifs //nas/films rw,srcaddr=192.0.2.9,addr=192.0.2.12
23 1 0:46 /sub /storage/series rw - nfs nas:/shows rw,mountaddr=192.0.2.5,addr=192.0.2.13
24 1 0:47 / /storage/missing rw - nfs nas:/other rw,mountaddr=192.0.2.5
25 1 0:48 / /storage/v6 rw - cifs //nas/v6 rw,addr=2001:db8::1
"""
        with mock.patch('builtins.open', return_value=io.StringIO(data)):
            return client.mounts()

    def test_mount_paths_and_ipv4_server_options(self):
        table = self.mount_table()
        for root, addr in [('TV Shows', '192.0.2.11'), ('films', '192.0.2.12'), ('series', '192.0.2.13')]:
            self.assertEqual(table['/storage/' + root][1], addr)
            self.assertTrue(client.is_share('/storage/' + root + '/sub/movie.mkv', table))
        for name in ('TV Shows/local', 'films2', 'films/../videos', 'missing', 'v6', 'videos'):
            self.assertFalse(client.is_share('/storage/' + name + '/a.mkv', table))
        with mock.patch('builtins.open', side_effect=OSError):
            self.assertEqual(client.mounts(), {})
        self.assertTrue(client.is_share('nfs://nas/movies/a.mkv', {}))

    def test_recent_mounted_nfs_beats_older_smb_even_with_many_local_files(self):
        self.database('MyVideos131.db', [('/storage/videos/', str(i), '2026-12-10') for i in range(25)] + [
            ('/storage/TV Shows/local/', 'local.mkv', '2026-12-09'),
            ('/storage/TV Shows/', 'new.mkv', '2026-12-08'),
            ('smb://nas/films/', 'old.mkv', '2026-12-07')])
        Stat.sizes = {'/storage/TV Shows/local/local.mkv': 3 * self.GB,
                      '/storage/TV Shows/new.mkv': self.GB, 'smb://nas/films/old.mkv': 2 * self.GB}
        with mock.patch.object(client, 'mounts', return_value=self.mount_table()):
            self.assertEqual(client.choose_file(), '/storage/TV Shows/new.mkv')

    def test_mounted_source_walk_ignores_nested_local_disk(self):
        Path(self.root, 'sources.xml').write_text(
            '<sources><video><source><path>/storage/TV Shows/</path></source></video></sources>')
        self.tree = {'/storage/TV Shows/': (['local'], ['tv.mkv']),
                     '/storage/TV Shows/local/': ([], ['local.mkv'])}
        Stat.sizes = {'/storage/TV Shows/tv.mkv': self.GB, '/storage/TV Shows/local/local.mkv': 3 * self.GB}
        with mock.patch.object(client, 'mounts', return_value=self.mount_table()):
            self.assertEqual(client.choose_file(), '/storage/TV Shows/tv.mkv')

    def test_largest_video_in_the_played_source_is_the_fallback(self):
        self.database('MyVideos131.db', [('smb://nas/films/kids/', 'short.mkv', '2026-12-02 12:00:00')])
        Path(self.root, 'sources.xml').write_text(
            '<sources><video><source><name>Other</name><path>nfs://other/</path></source>'
            '<source><name>Films</name><path>smb://nas/films/</path></source></video>'
            '<music><source><path>smb://nas/music/</path></source></music></sources>')
        self.tree = {'nfs://other/': ([], ['huge.mkv']),
                     'smb://nas/films/': (['kids', 'hd'], ['notes.iso.txt']),
                     'smb://nas/films/kids/': ([], ['short.mkv']),
                     'smb://nas/films/hd/': (['a'], ['film.m2ts', 'archive.zip']),
                     'smb://nas/films/hd/a/': (['b'], []), 'smb://nas/films/hd/a/b/': (['c'], []),
                     'smb://nas/films/hd/a/b/c/': ([], ['deep.mkv'])}
        Stat.sizes = {'smb://nas/films/kids/short.mkv': 500 * 1024 ** 2,
                      'smb://nas/films/hd/film.m2ts': 800 * 1024 ** 2,
                      'smb://nas/films/hd/archive.zip': 5 * self.GB,
                      'smb://nas/films/hd/a/b/c/deep.mkv': 9 * self.GB,
                      'nfs://other/huge.mkv': 9 * self.GB}
        self.assertEqual(client.choose_file(), 'smb://nas/films/hd/film.m2ts')
        Stat.sizes = {'nfs://other/huge.mkv': 100}
        self.assertIsNone(client.choose_file())

    def start_calls(self):
        return [call for call in self.request.call_args_list if call.args[0] == 'start']

    def test_more_info_then_start_reads_share_and_passes_resolved_address(self):
        self.dialog.yesnocustom.side_effect = [2, 1]
        reader = mock.Mock()
        reader.ready.return_value = True
        mock.patch.object(client, 'choose_file', return_value='smb://u:p@nas/films/big.mkv').start()
        make_reader = mock.patch.object(client, 'ShareReader', return_value=reader).start()
        resolve = mock.patch.object(client.socket, 'getaddrinfo',
                                    return_value=[(2, 1, 6, '', ('192.168.2.212', 0))]).start()
        mock.patch.object(client, 'pause_playback').start()
        client.open_dialog()
        self.dialog.textviewer.assert_called_once_with('33620', '33764')
        resolve.assert_called_once_with('nas', None, client.socket.AF_INET, client.socket.SOCK_STREAM)
        make_reader.assert_called_once_with('smb://u:p@nas/films/big.mkv')
        self.assertEqual(self.start_calls(), [mock.call('start', backend='share', address='192.168.2.212')])
        self.progress.assert_called_once_with(reader=reader)
        reader.stop.assert_called_once()
        self.dialog.select.assert_called_once_with('33765', ['33810', '33811'], preselect=0)

    def test_manual_choice_skips_search_and_uses_actual_mount_id_for_route(self):
        self.dialog.yesnocustom.return_value = 1
        self.dialog.select.return_value = 1
        movie = Path(self.root, 'movie.mkv')
        movie.touch()
        self.dialog.browse.return_value = str(movie)
        with movie.open() as handle:
            fields = Path('/proc/self/fdinfo/%d' % handle.fileno()).read_text().splitlines()
        mount_id = next(line.split()[1] for line in fields if line.startswith('mnt_id:'))
        table = {self.root: (mount_id, '192.0.2.12')}
        mock.patch.object(client, 'mounts', return_value=table).start()
        chooser = mock.patch.object(client, 'choose_file', return_value='smb://nas/a.mkv').start()
        mock.patch.object(client, 'pause_playback').start()
        reader = mock.patch.object(client, 'ShareReader').start()
        reader.return_value.ready.return_value = True
        client.open_dialog()
        chooser.assert_not_called()
        reader.assert_called_once_with(str(movie))
        self.assertEqual(self.start_calls(), [mock.call('start', backend='share', address='192.0.2.12')])
        table[self.root] = ('other', '192.0.2.12')
        client.open_dialog()
        self.assertEqual(len(self.start_calls()), 1)
        self.dialog.ok.assert_called_with('33620', '33784')

    def test_cancel_file_choice_does_not_read_or_search(self):
        self.dialog.yesnocustom.return_value = 1
        self.dialog.select.return_value = -1
        with mock.patch.object(client, 'choose_file') as chooser:
            client.open_dialog()
            chooser.assert_not_called()
        self.dialog.browse.assert_not_called()
        self.assertEqual(self.start_calls(), [])

    def test_cancel_kernel_mount_lookup_never_pauses_or_starts_reader(self):
        self.dialog.yesnocustom.return_value = 1
        self.dialog.select.return_value = 1
        self.dialog.browse.return_value = '/storage/mount/film.mkv'
        client.xbmcgui.DialogProgress.return_value.iscanceled.return_value = True
        with mock.patch.object(client, 'mounted_address', side_effect=self.blocked('192.0.2.12')), \
                mock.patch.object(client, 'pause_playback') as pause, \
                mock.patch.object(client, 'ShareReader') as reader:
            client.open_dialog()
            pause.assert_not_called()
            reader.assert_not_called()
        self.assertEqual(self.start_calls(), [])

    def test_slow_measurements_show_stage_rate_and_requirement(self):
        for stage, label in [('probe', 33812), ('send', 33813), ('receive', 33814), ('share', 33815)]:
            state = {'phase': 'inconclusive', 'reason': 'too_slow', 'speed_check': stage,
                     'measured_bps': 123_000_000, 'required_bps': 200_000_000 if stage == 'share' else 800_000_000}
            if stage == 'share':
                self.assertEqual(client.share_result_message(state), '33815 123 200')
                self.assertEqual(client.share_result_message(dict(state, reason='slow_timings')),
                                 '33815 123 200')
            else:
                self.assertEqual(client.result_message(state), '33729\n%d 123 800' % label)
        self.assertEqual(client.result_message({'phase': 'inconclusive', 'reason': 'too_slow',
                                                'error': 'old service'}), '33729\nold service')

    def test_decline_unreadable_and_local_files_start_nothing(self):
        reader = mock.Mock()
        reader.ready.return_value = False
        mock.patch.object(client, 'ShareReader', return_value=reader).start()
        mock.patch.object(client, 'pause_playback').start()
        chooser = mock.patch.object(client, 'choose_file', return_value=None).start()
        for answer in (0, -1):
            self.dialog.yesnocustom.side_effect = [answer]
            client.open_dialog()
        chooser.assert_not_called()
        for browsed, message in (('', None), ('/storage/videos/a.mkv', '33784'),
                                 ('nfs://nas/a.mkv', '33766')):
            with self.subTest(browsed=browsed):
                self.dialog.reset_mock()
                self.dialog.yesnocustom.side_effect = [1]
                self.dialog.browse.return_value = browsed
                client.open_dialog()
                self.dialog.browse.assert_called_once_with(1, '33765', 'video')
                if message:
                    self.dialog.ok.assert_called_once_with('33620', message)
        self.assertEqual(self.start_calls(), [])
        reader.stop.assert_called()

    def test_share_reader_reopens_after_errors_and_only_reads(self):
        reader = client.ShareReader('smb://nas/a.mkv')
        handles = []

        class File:
            def __init__(self, path, *mode):
                self.mode, self.chunks = mode, ([b'x' * 65536, OSError('link down')] if not handles
                                                else [b'y' * 10, None])
                handles.append(self)
                self.closed = False

            def readBytes(self, size):
                value = self.chunks.pop(0)
                if isinstance(value, Exception):
                    raise value
                if value is None:
                    reader.stop()
                    return b''
                return value

            def close(self):
                self.closed = True

            @staticmethod
            def size():
                return 0

        with mock.patch.object(client.xbmcvfs, 'File', File, create=True):
            reader.run()
        self.assertEqual(reader.total, 65546)
        self.assertTrue(reader.ready(0))
        self.assertEqual([(handle.mode, handle.closed) for handle in handles], [((), True), ((), True)])

    def test_share_reader_is_ready_when_file_opens_but_reads_stall(self):
        reader = client.ShareReader('smb://nas/a.mkv')
        self.assertFalse(reader.ready(0))

        class File:
            def __init__(self, path, *mode):
                pass

            @staticmethod
            def size():
                return 4 * 1024 ** 3

            @staticmethod
            def readBytes(size):
                reader.stop()
                return b''

            def close(self):
                pass

        with mock.patch.object(client.xbmcvfs, 'File', File, create=True):
            reader.run()
        self.assertEqual(reader.total, 0)
        self.assertTrue(reader.ready(0))

    def test_progress_reports_bytes_and_shows_one_line_result(self):
        self.progress_patcher.stop()
        reader = types.SimpleNamespace(total=123, stop=mock.Mock())
        busy = {'busy': True, 'phase': 'share_scanning', 'candidate': 6, 'candidate_number': 3,
                'candidate_total': 12}
        done = {'busy': False, 'phase': 'complete', 'changed': True, 'receive_bps': 941_200_000}
        self.request.side_effect = [busy, {'accepted': True}, done]
        progress = client.xbmcgui.DialogProgress.return_value
        progress.iscanceled.return_value = False
        with mock.patch.object(client.xbmc, 'Monitor', create=True) as monitor:
            monitor.return_value.abortRequested.return_value = False
            monitor.return_value.waitForAbort.return_value = False
            client.progress(reader=reader)
        self.assertEqual(self.request.call_args_list[1], mock.call('traffic', bytes=123))
        text = progress.update.call_args.args[1]
        self.assertTrue(text.startswith('33767 3 12\n33770 '))
        self.dialog.ok.assert_called_once_with('33620', '33771 941')

    def run_progress(self, cancel_after=None):
        self.progress_patcher.stop()
        progress = client.xbmcgui.DialogProgress.return_value
        progress.iscanceled.side_effect = (lambda: True) if cancel_after == 0 else (lambda: False)
        with mock.patch.object(client.xbmc, 'Monitor', create=True) as monitor:
            monitor.return_value.abortRequested.return_value = False
            monitor.return_value.waitForAbort.return_value = False
            client.progress()

    def test_progress_survives_missed_polls_and_retries_stop(self):
        busy = {'busy': True, 'phase': 'scanning'}
        done = {'busy': False, 'phase': 'cancelled', 'changed': False}
        # Missed poll, failed Stop, then the Stop is retried until the daemon accepts it.
        self.request.side_effect = [OSError('timeout'), OSError('timeout'), busy, {'accepted': True},
                                    ValueError('busy'), done]
        self.run_progress(cancel_after=0)
        actions = [call.args[0] for call in self.request.call_args_list]
        self.assertEqual(actions, ['status', 'cancel', 'status', 'cancel', 'status', 'status'])
        self.dialog.ok.assert_called_once_with('33620', client.result_message(done))

    def test_progress_stops_the_test_when_the_service_stays_unreachable(self):
        self.request.side_effect = OSError('timeout')
        with self.assertRaises(ValueError):
            self.run_progress()
        actions = [call.args[0] for call in self.request.call_args_list]
        self.assertEqual(actions.count('status'), client.STATUS_RETRIES + 1)
        self.assertEqual(actions[-1], 'cancel')
        client.xbmcgui.DialogProgress.return_value.close.assert_called()

    def test_progress_keeps_the_screensaver_off_so_back_reaches_stop(self):
        busy = {'busy': True, 'phase': 'verifying_receive'}
        done = {'busy': False, 'phase': 'cancelled', 'changed': False}
        self.request.side_effect = [busy, {'accepted': True}, done]
        self.run_progress(cancel_after=0)
        self.assertEqual([call.args[0] for call in self.request.call_args_list],
                         ['status', 'cancel', 'status'])
        self.assertEqual(self.builtin.call_args_list, [mock.call('InhibitScreensaver(true)'),
                                                       mock.call('InhibitScreensaver(false)')])

    def test_progress_keeps_going_when_a_share_traffic_report_is_missed(self):
        self.progress_patcher.stop()
        reader = types.SimpleNamespace(total=5, stop=mock.Mock())
        busy = {'busy': True, 'phase': 'share_scanning'}
        done = {'busy': False, 'phase': 'cancelled', 'changed': False}
        self.request.side_effect = [busy, OSError('timeout'), {'accepted': True}, done]
        client.xbmcgui.DialogProgress.return_value.iscanceled.return_value = True
        with mock.patch.object(client.xbmc, 'Monitor', create=True) as monitor:
            monitor.return_value.abortRequested.return_value = False
            monitor.return_value.waitForAbort.return_value = False
            client.progress(reader=reader)
        self.assertEqual([call.args[0] for call in self.request.call_args_list],
                         ['status', 'traffic', 'cancel', 'status'])
        self.dialog.ok.assert_called_once()

    def test_share_open_wait_can_be_cancelled_without_starting(self):
        reader = client.ShareReader('smb://nas/a.mkv')
        self.assertIsNone(reader.ready(5, cancelled=lambda: True))
        reader.accessible.set()
        self.assertTrue(reader.ready(5, cancelled=lambda: True))
        reader = mock.Mock()
        reader.ready.return_value = None
        mock.patch.object(client, 'ShareReader', return_value=reader).start()
        mock.patch.object(client, 'choose_file', return_value='smb://nas/a.mkv').start()
        mock.patch.object(client, 'pause_playback').start()
        self.dialog.yesnocustom.side_effect = [1]
        client.open_dialog()
        self.assertEqual(self.start_calls(), [])
        self.dialog.ok.assert_not_called()
        reader.stop.assert_called_once()

    def test_share_results_are_short_and_specific(self):
        expected = {('complete', None, False): '33776', ('cancelled', None, True): '33777',
                    ('corruption', 'no_timing', True): '33772', ('inconclusive', 'no_traffic', True): '33773',
                    ('inconclusive', 'too_slow', True): '33774', ('failed', 'not_onboard', True): '33775'}
        for (phase, reason, changed), text in expected.items():
            state = {'phase': phase, 'changed': changed, 'error': 'detail'}
            if reason:
                state['reason'] = reason
            self.assertEqual(client.share_result_message(state), text)
        self.assertEqual(client.share_progress_values({'phase': 'share_verifying'}),
                         (85, '33769\n33787'))
        self.assertEqual(client.share_progress_values({'phase': 'share_scanning'}, cancelled=True),
                         (0, '33728'))

    def test_saved_share_profile_shows_verified_speed(self):
        status = {'timing': {'factory': False, 'index': 30, 'state': 'applied'},
                  'profile': {'state': 'applied', 'kind': 'share_receive_checked', 'configured_index': 30},
                  'last_verification': {'kind': 'share_receive_checked', 'index': 30,
                                        'receive_bps': 941_200_000}}
        self.assertIn('33782 941', client.timing_values(status)[1])
        status['last_verification'] = None
        self.assertIn('33783', client.timing_values(status)[1])

    def test_error_watch_offers_fix_after_playback_and_respects_dont_ask(self):
        settings = {}
        mock.patch.object(client.oe, 'read_setting', create=True,
                          side_effect=lambda module, name: settings.get(name)).start()
        mock.patch.object(client.oe, 'write_setting', create=True,
                          side_effect=lambda module, name, value: settings.__setitem__(name, value)).start()
        playing = mock.patch.object(client.xbmc.Player, 'isPlaying', create=True).start()
        mock.patch.object(client.oe, 'pin_unlocked', create=True, return_value=True).start()
        fix = mock.patch.object(client, 'open_menu').start()
        notify = mock.patch.object(client.ui_tools, 'notification').start()
        watch = client.CorruptionWatch()
        playing.return_value = True
        for state in ('healthy', 'corruption', 'corruption', 'healthy', 'corruption'):
            self.request.return_value = self.health_status(state)
            watch.poll()
        notify.assert_called_once_with('33779')
        self.dialog.yesnocustom.assert_not_called()
        playing.return_value = False
        self.dialog.yesnocustom.return_value = 1
        watch.poll()
        watch.poll()
        fix.assert_called_once_with()
        self.dialog.yesnocustom.assert_called_once_with('33620', '33780', '33786', '33785', '33788')
        self.dialog.yesnocustom.return_value = 2
        self.home.clear()  # A new Kodi session can offer the fix again.
        watch = client.CorruptionWatch()
        self.flap(watch)
        self.assertEqual(settings, {'calibration_prompt': 'never'})
        self.home.clear()
        watch = client.CorruptionWatch()
        self.flap(watch)
        self.assertEqual(self.dialog.yesnocustom.call_count, 2)
        self.assertEqual(fix.call_count, 1)


    def monitor(self):
        monitor = mock.patch.object(client.xbmc, 'Monitor', create=True).start()
        monitor.return_value.abortRequested.return_value = False
        monitor.return_value.waitForAbort.return_value = False
        return monitor

    def test_reader_stops_before_every_terminal_dialog(self):
        self.progress_patcher.stop()
        self.monitor()
        for done in ({'busy': False, 'phase': 'complete', 'changed': True, 'receive_bps': 9e8},
                     {'busy': False, 'phase': 'failed', 'error': 'x'},
                     {'busy': False, 'phase': 'cancelled', 'changed': False}):
            with self.subTest(phase=done['phase']):
                reader = types.SimpleNamespace(total=1, stop=mock.Mock())
                stopped = []
                self.dialog.ok.side_effect = lambda *args: stopped.append(reader.stop.called)
                self.request.side_effect = [done]
                client.progress(reader=reader)
                self.assertEqual(stopped, [True])
        reader = mock.Mock()
        reader.ready.return_value = True
        mock.patch.object(client, 'ShareReader', return_value=reader).start()
        mock.patch.object(client, 'choose_file', return_value='smb://nas/a.mkv').start()
        mock.patch.object(client, 'pause_playback').start()
        mock.patch.object(client, 'share_address', return_value=None).start()
        mock.patch.object(client, 'progress', side_effect=ValueError('lost')).start()
        for ready in (True, False):
            with self.subTest(ready=ready):
                reader.reset_mock()
                reader.ready.return_value = ready
                stopped = []
                self.dialog.ok.side_effect = lambda *args: stopped.append(reader.stop.called)
                self.dialog.yesnocustom.side_effect = [1]
                self.request.side_effect = None
                client.open_dialog()
                self.assertEqual(stopped, [True])

    def test_reader_time_limit_applies_inside_the_read_loop(self):
        reader = client.ShareReader('smb://nas/a.mkv')
        calls = []

        class File:
            def __init__(self, path):
                pass

            @staticmethod
            def size():
                return 1

            @staticmethod
            def readBytes(size):
                calls.append(size)
                if len(calls) > 100:
                    reader.stop()
                    return b''
                return b'x' * 10

            def close(self):
                pass

        clock = itertools.count(0, client.READ_LIMIT_SECONDS / 3)
        with mock.patch.object(client.xbmcvfs, 'File', File, create=True), \
                mock.patch.object(client.time, 'monotonic', lambda: next(clock)):
            reader.run()
        self.assertEqual(reader.total, 10)

    def test_slow_link_after_a_timing_change_is_reported(self):
        self.progress_patcher.stop()
        self.monitor()
        adapter = lambda carrier, speed: {'carrier': carrier, 'speed_mbps': speed,
                                          'gigabit_full': speed == 1000}
        restored = {'busy': False, 'phase': 'restored', 'adapter': adapter(False, None)}
        self.request.side_effect = [restored, dict(restored, adapter=adapter(True, 100))]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33661\n33796 100')
        self.request.side_effect = [dict(restored, adapter=adapter(True, 1000))]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33661')
        self.request.side_effect = [{'busy': False, 'phase': 'complete', 'adapter': adapter(True, 100)}]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33646')

    def test_link_that_was_already_slow_before_the_action_is_not_blamed_on_it(self):
        self.progress_patcher.stop()
        self.monitor()
        adapter = lambda carrier, speed: {'carrier': carrier, 'speed_mbps': speed,
                                          'gigabit_full': speed == 1000}
        restored = {'busy': False, 'phase': 'restored', 'adapter': adapter(True, 100)}
        before = lambda speed: {'carrier': True, 'speed_mbps': speed, 'gigabit_full': speed == 1000}
        self.request.side_effect = [dict(restored, link_before=before(100))]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33661')
        self.request.side_effect = [dict(restored, link_before=before(1000))]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33661\n33796 100')
        lost = dict(restored, adapter=adapter(False, None), link_before=before(100))
        self.request.side_effect = [lost, lost]
        clock = itertools.count(0, client.LINK_WAIT_SECONDS)
        with mock.patch.object(client.time, 'monotonic', lambda: next(clock)):
            client.progress()
        self.dialog.ok.assert_called_with('33620', '33661\n33799')

    def test_recent_file_checks_have_a_deadline(self):
        mock.patch.object(client, 'recent_share_files',
                          return_value=['smb://nas/a.mkv', 'smb://nas/b.mkv', 'smb://nas/c.mkv']).start()
        mock.patch.object(client, 'network_sources', return_value=[]).start()
        exists = mock.patch.object(client.xbmcvfs, 'exists', return_value=False, create=True).start()
        clock = itertools.count(0, 10)
        with mock.patch.object(client.time, 'monotonic', lambda: next(clock)):
            self.assertIsNone(client.choose_file())
        self.assertEqual(exists.call_count, 1)

    def blocked(self, result=None, error=None, before=None):
        release = threading.Event()
        self.addCleanup(release.set)

        def wait(*args, **kwargs):
            if before:
                before()
            release.wait(5)
            if error:
                raise error
            return result
        return wait

    def test_file_search_and_address_lookup_can_be_cancelled(self):
        mock.patch.object(client, 'pause_playback').start()
        progress = client.xbmcgui.DialogProgress.return_value
        progress.iscanceled.return_value = True
        mock.patch.object(client, 'choose_file', side_effect=self.blocked('smb://nas/a.mkv')).start()
        self.dialog.yesnocustom.side_effect = [1]
        started = time.monotonic()
        client.open_dialog()
        self.assertLess(time.monotonic() - started, 2)
        self.dialog.browse.assert_not_called()
        cancel = {'on': False}
        progress.iscanceled.side_effect = lambda: cancel['on']
        client.choose_file.side_effect = None
        client.choose_file.return_value = 'smb://NAS/a.mkv'
        reader = mock.Mock()
        reader.ready.return_value = True
        mock.patch.object(client, 'ShareReader', return_value=reader).start()
        mock.patch.object(client.socket, 'getaddrinfo', side_effect=self.blocked(
            error=OSError('no NetBIOS'), before=lambda: cancel.update(on=True))).start()
        self.dialog.yesnocustom.side_effect = [1]
        started = time.monotonic()
        client.open_dialog()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(self.start_calls(), [])
        reader.stop.assert_called()

    def test_cancel_while_opening_prevents_the_start(self):
        cancel = {'on': False}
        client.xbmcgui.DialogProgress.return_value.iscanceled.side_effect = lambda: cancel['on']
        reader = mock.Mock()
        reader.ready.return_value = True
        mock.patch.object(client, 'ShareReader', return_value=reader).start()
        mock.patch.object(client, 'choose_file', return_value='smb://nas/a.mkv').start()
        mock.patch.object(client, 'pause_playback').start()
        mock.patch.object(client, 'share_address',
                          side_effect=lambda path: cancel.update(on=True) or '192.168.2.2').start()
        self.dialog.yesnocustom.side_effect = [1]
        client.open_dialog()
        self.assertEqual(self.start_calls(), [])
        self.progress.assert_not_called()

    def test_unresolvable_share_name_starts_without_route_check(self):
        mock.patch.object(client, 'ShareReader').start().return_value.ready.return_value = True
        mock.patch.object(client, 'choose_file', return_value='smb://MEDIA-PC/films/a.mkv').start()
        mock.patch.object(client, 'pause_playback').start()
        mock.patch.object(client.socket, 'getaddrinfo', side_effect=client.socket.gaierror('NetBIOS')).start()
        self.dialog.yesnocustom.side_effect = [1]
        client.open_dialog()
        self.assertEqual(self.start_calls(), [mock.call('start', backend='share', address=None)])
        self.progress.assert_called_once()

    def test_lost_start_reply_is_an_unknown_outcome(self):
        self.request.side_effect = [client.socket.timeout('timed out'), {'busy': True}]
        client.send('start', backend='share')
        self.request.side_effect = [client.socket.timeout('timed out'), {'busy': False}]
        with self.assertRaisesRegex(ValueError, '33798'):
            client.send('start', backend='share')
        self.request.side_effect = [OSError('refused')]
        with self.assertRaisesRegex(OSError, 'refused'):
            client.send('start', backend='share')

    def watcher(self, pin=True):
        mock.patch.object(client.oe, 'read_setting', create=True, return_value=None).start()
        mock.patch.object(client.oe, 'pin_unlocked', create=True, return_value=pin).start()
        mock.patch.object(client.xbmc.Player, 'isPlaying', create=True, return_value=False).start()
        return client.CorruptionWatch(), mock.patch.object(client, 'open_menu').start()

    @staticmethod
    def health_status(state, errors=3):
        return {'supported': True, 'busy': False,
                'health': {'state': state, 'window_seconds': 60,
                           'crc_delta': errors if state == 'corruption' else 0}}

    def flap(self, watch):
        for state in ('healthy', 'corruption'):
            self.request.return_value = self.health_status(state)
            watch.poll()

    def test_isolated_errors_stay_visible_without_using_the_session_warning(self):
        watch, fix = self.watcher()
        notify = mock.patch.object(client.ui_tools, 'notification').start()
        for playing in (True, False):
            client.xbmc.Player.isPlaying.return_value = playing
            for count in (1, 1, 1, 2, 2, None, '3'):
                status = self.health_status('corruption', count)
                self.request.return_value = status
                watch.poll()
                self.assertIn('33622', client.row_values(status)['CalibrationHealth'])
        notify.assert_not_called()
        self.dialog.yesnocustom.assert_not_called()
        self.assertEqual(self.home, {})
        self.request.return_value = self.health_status('corruption', 3)
        watch.poll()
        self.dialog.yesnocustom.assert_called_once()
        fix.assert_not_called()

    def test_playback_warning_counts_errors_in_one_window_only(self):
        watch, _ = self.watcher()
        notify = mock.patch.object(client.ui_tools, 'notification').start()
        client.xbmc.Player.isPlaying.return_value = True
        for count in (1, 2, 1, 2):
            self.request.return_value = self.health_status('corruption', count)
            watch.poll()
        notify.assert_not_called()
        for count in (3, 4, 12):
            self.request.return_value = self.health_status('corruption', count)
            watch.poll()
        notify.assert_called_once_with('33779')
        self.dialog.yesnocustom.assert_not_called()

    def test_fix_now_from_the_error_prompt_needs_the_settings_pin(self):
        watch, fix = self.watcher(pin=False)
        self.dialog.yesnocustom.return_value = 1
        self.flap(watch)
        client.oe.pin_unlocked.assert_called_once_with()
        fix.assert_not_called()
        client.oe.pin_unlocked.return_value = True
        self.flap(watch)
        fix.assert_not_called()
        self.home.clear()
        self.flap(client.CorruptionWatch())
        fix.assert_called_once_with()

    def test_retained_packet_errors_do_not_prompt_again_after_a_restart(self):
        watch, fix = self.watcher()
        self.dialog.yesnocustom.return_value = 0
        self.request.return_value = {'supported': True, 'busy': False,
                                     'health': {'state': 'corruption', 'retained': True, 'crc_delta': 8,
                                                'measured_at': 5}}
        watch.poll()
        watch.poll()
        self.dialog.yesnocustom.assert_not_called()
        self.request.return_value = self.health_status('corruption')
        watch.poll()
        self.assertEqual(self.dialog.yesnocustom.call_count, 1)
        fix.assert_not_called()

    def deferred_prompt(self, later):
        """Errors appear during playback; `later` is the health when playback stops."""
        watch, fix = self.watcher()
        self.dialog.yesnocustom.return_value = 1
        client.xbmc.Player.isPlaying.return_value = True
        self.request.return_value = self.health_status('corruption')
        watch.poll()
        self.assertEqual(watch.state, 'pending')
        self.dialog.yesnocustom.assert_not_called()
        client.xbmc.Player.isPlaying.return_value = False
        self.request.return_value = {'supported': True, 'busy': False, 'health': later}
        watch.poll()
        watch.poll()
        return watch, fix

    def test_a_deferred_prompt_is_dropped_after_recovery(self):
        watch, fix = self.deferred_prompt({'state': 'healthy'})
        self.dialog.yesnocustom.assert_not_called()
        self.assertEqual(watch.state, 'done')
        fix.assert_not_called()

    def test_a_deferred_prompt_is_dropped_when_only_retained_errors_remain(self):
        watch, fix = self.deferred_prompt({'state': 'corruption', 'retained': True,
                                           'crc_delta': 9, 'measured_at': 5})
        self.dialog.yesnocustom.assert_not_called()
        self.assertEqual(watch.state, 'done')
        fix.assert_not_called()

    def test_a_deferred_prompt_expires_below_the_warning_threshold(self):
        watch, fix = self.deferred_prompt({'state': 'corruption', 'crc_delta': 2})
        self.flap(watch)
        self.dialog.yesnocustom.assert_not_called()
        self.assertEqual(watch.state, 'done')
        fix.assert_not_called()

    def test_a_deferred_prompt_opens_when_errors_continue_after_playback(self):
        watch, fix = self.deferred_prompt({'state': 'corruption', 'crc_delta': 3})
        self.assertEqual(self.dialog.yesnocustom.call_count, 1)
        fix.assert_called_once_with()

    def test_not_now_is_not_asked_again_while_health_flaps(self):
        watch, fix = self.watcher()
        self.dialog.yesnocustom.return_value = 0
        for _ in range(3):
            self.flap(watch)
        self.assertEqual(self.dialog.yesnocustom.call_count, 1)
        with mock.patch.object(client.time, 'monotonic', return_value=time.monotonic() + 86400):
            self.flap(watch)
            self.flap(client.CorruptionWatch())
        self.assertEqual(self.dialog.yesnocustom.call_count, 1)
        self.home.clear()
        self.flap(client.CorruptionWatch())
        self.assertEqual(self.dialog.yesnocustom.call_count, 2)
        fix.assert_not_called()

    def test_intermittent_errors_notify_once_and_defer_only_one_dialog(self):
        watch, fix = self.watcher()
        notify = mock.patch.object(client.ui_tools, 'notification').start()
        client.xbmc.Player.isPlaying.return_value = True
        self.dialog.yesnocustom.return_value = 1
        self.flap(watch)
        for change in ({'busy': True}, {'supported': False},
                       {'health': {'state': 'corruption', 'retained': True, 'crc_delta': 3}},
                       {'health': {'state': 'link_down'}}):
            self.request.return_value = dict(self.status, **change)
            watch.poll()
            self.flap(watch)
        watch = client.CorruptionWatch()  # Settings service restarted during playback.
        self.flap(watch)
        notify.assert_called_once_with('33779')
        self.dialog.yesnocustom.assert_not_called()
        client.xbmc.Player.isPlaying.return_value = False
        watch.poll()
        self.flap(watch)
        client.xbmc.Player.isPlaying.return_value = True
        self.flap(client.CorruptionWatch())
        notify.assert_called_once_with('33779')
        self.dialog.yesnocustom.assert_called_once()
        fix.assert_called_once_with()

    def test_disabling_notifications_blocks_both_paths_and_pending_dialog(self):
        watch, fix = self.watcher()
        notify = mock.patch.object(client.ui_tools, 'notification').start()
        client.oe.read_setting.return_value = 'never'
        self.flap(watch)
        client.xbmc.Player.isPlaying.return_value = True
        self.flap(watch)
        notify.assert_not_called()
        client.oe.read_setting.return_value = 'ask'
        watch.poll()
        notify.assert_called_once_with('33779')
        client.oe.read_setting.return_value = 'never'
        client.xbmc.Player.isPlaying.return_value = False
        watch.poll()
        client.oe.read_setting.return_value = 'ask'
        self.flap(watch)
        self.dialog.yesnocustom.assert_not_called()
        fix.assert_not_called()

    def test_cancel_while_the_search_finishes_is_not_lost(self):
        mock.patch.object(client, 'pause_playback').start()
        release = threading.Event()
        self.addCleanup(release.set)
        searching, opening = mock.Mock(), mock.Mock()
        opening.iscanceled.return_value = False
        presses = iter([False])
        searching.iscanceled.side_effect = lambda: release.set() or next(presses, True)
        client.xbmcgui.DialogProgress.side_effect = [searching, opening]
        mock.patch.object(client, 'choose_file',
                          side_effect=lambda stop: release.wait(5) and 'smb://nas/a.mkv').start()
        reader = mock.patch.object(client, 'ShareReader').start()
        mock.patch.object(client, 'share_address', return_value=None).start()
        self.dialog.yesnocustom.side_effect = [1]
        client.open_dialog()
        reader.assert_not_called()
        self.assertEqual(self.start_calls(), [])

    def gated_reader(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        reads = []

        class File:
            def __init__(self, path):
                pass

            @staticmethod
            def size():
                return 1

            @staticmethod
            def readBytes(size):
                reads.append(size)
                if len(reads) == 1:
                    return b'x'
                gate.wait(10)
                return b''

            def close(self):
                pass

        mock.patch.object(client.xbmcvfs, 'File', File, create=True).start()
        reader = client.ShareReader('smb://nas/a.mkv')
        reader.start()
        self.assertTrue(reader.accessible.wait(2))
        while len(reads) < 2:
            time.sleep(0.01)
        return reader, gate

    def test_result_dialog_waits_for_the_active_share_read(self):
        self.progress_patcher.stop()
        self.monitor()
        done = {'busy': False, 'phase': 'complete', 'changed': True, 'receive_bps': 9e8}
        reader, gate = self.gated_reader()
        alive = []
        self.dialog.ok.side_effect = lambda *args: alive.append(reader.is_alive())
        threading.Timer(0.3, gate.set).start()
        self.request.side_effect = [done]
        client.progress(reader=reader)
        self.assertEqual(alive, [False])
        reader, gate = self.gated_reader()
        alive.clear()
        log.log.reset_mock()
        mock.patch.object(client, 'READER_STOP_SECONDS', 0.3).start()
        self.request.side_effect = [done]
        started = time.monotonic()
        client.progress(reader=reader)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(alive, [True])
        self.assertIn('still active', log.log.call_args_list[0].args[0])

    def socket_replies(self, *replies):
        queue, sent = list(replies), []

        class Socket:
            def __init__(self, *args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def settimeout(self, seconds):
                pass

            def connect(self, path):
                pass

            def sendall(self, data):
                sent.append(json.loads(data)['action'])

            def recv(self, size):
                reply = queue.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        mock.patch.object(client, 'request', REAL_REQUEST).start()
        mock.patch.object(client.socket, 'socket', Socket).start()
        return sent

    def test_lost_reply_after_sending_asks_status_and_never_resends(self):
        busy = b'{"version": 1, "ok": true, "busy": true}'
        idle = b'{"version": 1, "ok": true, "busy": false}'
        for lost in (ConnectionResetError('reset'), BrokenPipeError('pipe'), b'', b'{not json'):
            with self.subTest(lost=lost):
                sent = self.socket_replies(lost, busy)
                client.send('start', backend='share')
                self.assertEqual(sent, ['start', 'status'])
                mock.patch.stopall()
                sent = self.socket_replies(lost, idle)
                with self.assertRaisesRegex(ValueError, '33798'):
                    client.send('clear')
                self.assertEqual(sent, ['clear', 'status'])
                mock.patch.stopall()
        sent = self.socket_replies(b'{"version": 1, "ok": false, "error": "busy"}')
        with self.assertRaisesRegex(ValueError, '^busy$'):
            client.send('restore')
        self.assertEqual(sent, ['restore'])

    def test_lost_status_during_a_control_action_is_an_unknown_outcome(self):
        self.progress_patcher.stop()
        self.monitor()
        mock.patch.object(client, 'STATUS_RETRIES', 2).start()
        client.xbmcgui.DialogProgress.return_value.iscanceled.return_value = True
        for phase, message in (('clearing', '33798'), ('scanning', '33647')):
            with self.subTest(phase=phase):
                self.request.reset_mock()
                replies = [{'busy': True, 'phase': phase}]

                def reply(action, **kwargs):
                    if action == 'status' and replies:
                        return replies.pop()
                    raise OSError('gone')
                self.request.side_effect = reply
                with self.assertRaisesRegex(ValueError, message):
                    client.progress()
                cancels = [call for call in self.request.call_args_list if call.args[0] == 'cancel']
                self.assertEqual(bool(cancels), phase == 'scanning')

    def test_link_check_reports_no_link_and_honours_cancel_and_exit(self):
        self.progress_patcher.stop()
        monitor = self.monitor().return_value
        restored = {'busy': False, 'phase': 'restored',
                    'adapter': {'carrier': False, 'gigabit_full': False, 'speed_mbps': None}}
        with mock.patch.object(client, 'LINK_WAIT_SECONDS', 0):
            self.request.side_effect = [restored]
            client.progress()
        self.dialog.ok.assert_called_with('33620', '33661\n33799')
        progress = client.xbmcgui.DialogProgress.return_value
        progress.iscanceled.side_effect = [False, False, False, True]
        self.request.reset_mock()
        self.request.side_effect = [restored, restored]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33661')
        self.assertEqual(self.request.call_count, 2)
        progress.iscanceled.side_effect = None
        self.dialog.ok.reset_mock()
        monitor.abortRequested.side_effect = [False, True]
        monitor.waitForAbort.return_value = True
        self.request.side_effect = [restored]
        client.progress()
        self.dialog.ok.assert_not_called()

    def test_public_repair_checks_the_link_speed(self):
        self.progress_patcher.stop()
        self.monitor()
        self.request.side_effect = [{'busy': False, 'phase': 'public_complete',
                                     'adapter': {'carrier': True, 'gigabit_full': False,
                                                 'speed_mbps': 100}}]
        client.progress()
        self.dialog.ok.assert_called_with('33620', '33682\n33796 100')


    def test_accepted_control_action_without_any_status_is_an_unknown_outcome(self):
        self.progress_patcher.stop()
        self.monitor()
        mock.patch.object(client, 'STATUS_RETRIES', 2).start()
        mock.patch.object(client, 'NumericEntry').start().return_value.result = '5'
        client.xbmcgui.DialogProgress.return_value.iscanceled.return_value = True
        self.dialog.yesno.return_value = True

        def reply(action, **kwargs):
            if action in ('status', 'cancel'):
                raise OSError('gone')
            return {}
        self.request.side_effect = reply
        for name, run in (('manual', client.open_manual_dialog),
                          ('clear', lambda: client.open_menu()),
                          ('restore', lambda: client.open_menu())):
            with self.subTest(action=name):
                self.request.reset_mock()
                self.dialog.ok.reset_mock()
                picks = iter([{'clear': 1, 'restore': 0}.get(name, 0)])
                self.dialog.select.side_effect = lambda *args, **kwargs: next(picks, -1)
                run()
                self.request.assert_any_call(name, **({'index': 5, 'consent': True}
                                                      if name == 'manual' else {}))
                self.assertNotIn('cancel', [call.args[0] for call in self.request.call_args_list])
                self.assertIn('33798', [call.args[1] for call in self.dialog.ok.call_args_list])

    def test_new_cancel_skips_the_link_check_after_a_cancelled_job(self):
        self.progress_patcher.stop()
        self.monitor()
        job, check = mock.Mock(), mock.Mock()
        job.iscanceled.return_value = True
        check.iscanceled.side_effect = [False, False, True]
        client.xbmcgui.DialogProgress.side_effect = [job, check]
        cancelled = {'busy': False, 'phase': 'cancelled',
                     'adapter': {'carrier': False, 'gigabit_full': False, 'speed_mbps': None}}
        self.request.side_effect = [cancelled] * 3
        client.progress()
        self.assertEqual(self.request.call_count, 2)
        self.dialog.ok.assert_called_once_with('33620', '33648')
        job.close.assert_called()
        check.close.assert_called()


    def test_link_check_runs_fully_when_the_shared_dialog_stays_cancelled(self):
        self.progress_patcher.stop()
        self.monitor()
        job, check = mock.Mock(), mock.Mock()
        job.iscanceled.return_value = True
        check.iscanceled.return_value = True
        order = mock.Mock()
        order.attach_mock(job.close, 'job_close')
        order.attach_mock(self.builtin, 'builtin')
        order.attach_mock(check.create, 'check_create')
        client.xbmcgui.DialogProgress.side_effect = [job, check]
        cancelled = {'busy': False, 'phase': 'cancelled',
                     'adapter': {'carrier': False, 'gigabit_full': False, 'speed_mbps': None}}
        self.request.side_effect = [cancelled] * 3
        clock = itertools.count(0, client.LINK_WAIT_SECONDS / 2.5)
        with mock.patch.object(client.time, 'monotonic', lambda: next(clock)):
            client.progress()
        # The old dialog closes, then is force-closed, before the link-check dialog opens.
        calls = [c[0] for c in order.mock_calls if c[0] in ('job_close', 'check_create')
                 or c == mock.call.builtin('Dialog.Close(progressdialog,true)', True)]
        self.assertEqual(calls, ['job_close', 'builtin', 'check_create'])
        # One job status, then link polls until the deadline instead of an instant skip.
        self.assertEqual(self.request.call_count, 3)
        self.dialog.ok.assert_called_once_with('33620', '33648\n33799')


if __name__ == '__main__':
    unittest.main()
