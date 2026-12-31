# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the power button action setting writes, reads and removes its overrides."""

from pathlib import Path
import os
import runpy
import sys
import tempfile
import unittest
from unittest import mock

import kodi_stubs

kodi_stubs.install()
ROOT = Path(__file__).resolve().parents[1]
with mock.patch.dict(sys.modules, {'oeWindows': mock.Mock(), 'wifi_profile': mock.Mock()}):
    module = runpy.run_path(str(ROOT / 'src/resources/lib/modules/hardware.py'))
    Hardware = module['hardware']


class PowerKeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.oe = mock.Mock()
        self.oe.read_setting.return_value = None
        self.oe.get_config_ini.return_value = '0'
        self.oe._.side_effect = lambda string_id: 'label%d' % string_id
        self.hardware = Hardware(self.oe)
        self.hardware.power_key_logind_conf = os.path.join(tmp.name, 'logind.conf.d', 'power.conf')
        self.hardware.power_key_keymap = os.path.join(tmp.name, 'keymaps', 'power.xml')
        self.hardware.power_state = os.path.join(tmp.name, 'state')
        self.write_power_state('freeze mem disk\n')
        self.setting = self.hardware.struct['power']['settings']['power_key']

    def write_power_state(self, states):
        with open(self.hardware.power_state, 'w') as state:
            state.write(states)

    def select(self, action, reload_status=0):
        item = mock.Mock()
        item.getProperty.side_effect = {'entry': 'power_key', 'category': 'power',
                                        'value': action}.__getitem__
        with mock.patch.object(self.hardware, 'set_value',
                               side_effect=lambda _: self.setting.update(value=action)) as save, \
             mock.patch('subprocess.call', return_value=reload_status) as call, \
             mock.patch.object(module['xbmc'], 'executebuiltin', create=True) as builtin:
            self.hardware.set_power_key(item)
        return save, call, builtin

    def apply(self, action, reload_status=0):
        save, call, builtin = self.select(action, reload_status)
        save.assert_called_once()
        call.assert_called_once_with(['systemctl', 'reload', 'systemd-logind'])
        builtin.assert_called_once_with('Action(reloadkeymaps)')

    def load(self):
        with mock.patch.object(self.hardware, 'fill_values_by_xml'), \
             mock.patch.object(self.hardware, 'load_wifi_throughput'), \
             mock.patch.object(self.hardware, 'inject_check_compatibility', return_value=False), \
             mock.patch.object(self.hardware, 'check_compatibility', return_value=False), \
             mock.patch('os.listdir', return_value=[]):
            self.hardware.load_values()

    def test_each_action_round_trips_and_default_removes_overrides(self):
        for action in ('ignore', 'suspend', 'poweroff'):
            with self.subTest(action=action):
                self.apply(action)
                self.assertEqual(self.hardware.read_power_key(), action)
                overridden = action != 'poweroff'
                self.assertEqual(os.path.exists(self.hardware.power_key_logind_conf), overridden)
                self.assertEqual(os.path.exists(self.hardware.power_key_keymap), overridden)
                if overridden:
                    with open(self.hardware.power_key_logind_conf) as conf:
                        self.assertIn('[Login]\nHandlePowerKey=%s\n' % action, conf.read())
                    kodi = {'ignore': 'noop', 'suspend': 'Suspend()'}[action]
                    with open(self.hardware.power_key_keymap) as keymap:
                        content = keymap.read()
                    for section in ('keyboard', 'remote'):
                        self.assertIn('<%s>\n      <power>%s</power>\n    </%s>'
                                      % (section, kodi, section), content)

    def test_keymap_loads_after_kodi_and_user_keymaps(self):
        name = os.path.basename(Hardware.power_key_keymap)
        self.assertEqual(sorted([name, 'keyboard.xml', 'remote.xml', 'gen.xml'])[-1], name)

    def test_failed_write_restores_files_and_keeps_the_saved_choice(self):
        self.apply('ignore')
        real_replace = os.replace

        def fail_on_keymap(src, dst):
            if dst == self.hardware.power_key_keymap:
                raise OSError('disk full')
            real_replace(src, dst)
        with mock.patch('os.replace', side_effect=fail_on_keymap):
            save, call, builtin = self.select('suspend')
        save.assert_not_called()
        call.assert_not_called()
        self.assertEqual(self.hardware.read_power_key(), 'ignore')
        with open(self.hardware.power_key_keymap) as keymap:
            self.assertIn('<power>noop</power>', keymap.read())

    def test_damaged_override_files_are_still_replaced(self):
        for path in (self.hardware.power_key_logind_conf, self.hardware.power_key_keymap):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as damaged:
                damaged.write(b'\xff\xfe not utf-8')
        self.apply('poweroff')
        self.assertFalse(os.path.exists(self.hardware.power_key_logind_conf))
        self.assertFalse(os.path.exists(self.hardware.power_key_keymap))

    def test_failed_logind_reload_is_logged_and_choice_kept(self):
        self.apply('suspend', reload_status=1)
        self.assertEqual(self.hardware.read_power_key(), 'suspend')
        self.assertIn('reload failed', str(self.oe.dbg_log.call_args_list))

    def test_sleep_is_offered_only_when_the_kernel_supports_it(self):
        self.write_power_state('disk\n')
        self.load()
        self.assertEqual(self.setting['values'], ['label32539###ignore', 'label32541###poweroff'])
        self.apply('suspend')
        self.load()
        self.assertIn('label32540###suspend', self.setting['values'])

    def test_power_section_is_shown_with_current_action_on_any_device(self):
        self.apply('suspend')
        self.load()
        self.assertNotIn('hidden', self.hardware.struct['power'])
        self.assertEqual(self.setting['value'], 'suspend')
        self.assertEqual(self.setting['values'], ['label32539###ignore', 'label32540###suspend',
                                                  'label32541###poweroff'])
        self.oe.dbg_log.assert_called_with('hardware::load_values', 'exit_function', 0)


if __name__ == '__main__':
    unittest.main()
