# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2018-present Team CoreELEC (https://coreelec.org)

import os
import re
import glob
import xbmc
import xbmcgui
import oeWindows
import threading
import subprocess
import shutil
import platform
import random
import wifi_profile

class hardware:
    ENABLED = False
    need_inject = False
    check_for_reboot = False
    menu = {'8': {
        'name': 32004,
        'menuLoader': 'load_menu',
        'listTyp': 'list',
        'InfoText': 780,
        }}

    power_compatible_devices = [
        'odroid_n2',
        'odroid_c4',
    ]

    # (logind HandlePowerKey=, label, Kodi keymap action). Kodi grabs the
    # input devices while it runs, so its keymap handles the power key of
    # keyboards, IR remotes and CEC; logind only sees the key when Kodi is
    # not running. 'poweroff' is the image default (logind.conf and Kodi's
    # own keymaps), so it needs no override files.
    power_key_actions = [
        ('ignore', 32539, 'noop'),
        ('suspend', 32540, 'Suspend()'),
        ('poweroff', 32541, None),
    ]
    power_key_default = 'poweroff'
    power_key_logind_conf = '/storage/.config/logind.conf.d/coreelec-power-key.conf'
    # Kodi loads user keymaps in name order and later files win, so this name
    # sorts after keyboard.xml, remote.xml and gen.xml.
    power_key_keymap = '/storage/.kodi/userdata/keymaps/zz-coreelec-power-key.xml'
    power_state = '/sys/power/state'

    remotes = [
        {
            "name": "Hardkernel",
            "remotewakeup": "0x23dc4db2",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "Minix",
            "remotewakeup": "0xe718fe01",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "Beelink",
            "remotewakeup": "0xa659ff00",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "Beelink 2",
            "remotewakeup": "0xae517f80",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "Khadas",
            "remotewakeup": "0xeb14ff00",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "Khadas VTV",
            "remotewakeup": "0xff00fe01",
            "decode_type": "0x0",
            "remotewakeupmask": "0xffffffff"
        },
        {
            "name": "MCE",
            "remotewakeup": "0x800f040c",
            "decode_type": "0x5",
            "remotewakeupmask": "0xffff7fff"
        },
    ]

    disk_idle_times = [
        {
            "name": "Disabled",
            "value": "0"
        },
        {
            "name": "5 Minutes",
            "value": "300"
        },
        {
            "name": "10 Minutes",
            "value": "600"
        },
        {
            "name": "20 Minutes",
            "value": "1200"
        },
        {
            "name": "30 Minutes",
            "value": "1800"
        },
        {
            "name": "1 Hour",
            "value": "3600"
        },
        {
            "name": "2 Hours",
            "value": "7200"
        },
        {
            "name": "5 Hours",
            "value": "18000"
        },
    ]

    def __init__(self, oeMain):
        try:
            oeMain.dbg_log('hardware::__init__', 'enter_function', 0)
            self.oe = oeMain
            self.struct = {
                'fan': {
                    'order': 1,
                    'name': 32500,
                    'not_supported': [],
                    'settings': {
                        'fan_mode': {
                            'order': 1,
                            'name': 32510,
                            'InfoText': 781,
                            'value': 'off',
                            'action': 'initialize_fan',
                            'type': 'multivalue',
                            'values': ['off', 'auto', 'manual'],
                            },
                        'fan_level': {
                            'order': 2,
                            'name': 32511,
                            'InfoText': 782,
                            'value': '0',
                            'action': 'set_fan_level',
                            'type': 'multivalue',
                            'values': ['0','1','2','3'],
                            'parent': {
                                'entry': 'fan_mode',
                                'value': ['manual'],
                                },
                            },

                        },
                    },
                'power': {
                    'order': 2,
                    'name': 32501,
                    'not_supported': [],
                    'compatible_model': self.power_compatible_devices,
                    'settings': {
                        'inject_bl301': {
                            'order': 1,
                            'name': 32515,
                            'InfoText': 785,
                            'value': '0',
                            'action': 'set_bl301',
                            'type': 'bool',
                            },
                        'remote_power': {
                            'order': 2,
                            'name': 32516,
                            'InfoText': 786,
                            'value': '',
                            'action': 'set_remote_power',
                            'type': 'multivalue',
                            'values': ['Unknown'],
                            },
                        'wol': {
                            'order': 3,
                            'name': 32517,
                            'InfoText': 787,
                            'value': '0',
                            'action': 'set_wol',
                            'type': 'bool',
                            },
                        'usbpower': {
                            'order': 4,
                            'name': 32518,
                            'InfoText': 788,
                            'value': '0',
                            'action': 'set_usbpower',
                            'type': 'bool',
                            },
                        'power_key': {
                            'order': 5,
                            'name': 32538,
                            'InfoText': 915,
                            'value': self.power_key_default,
                            'action': 'set_power_key',
                            'type': 'multivalue',
                            'values': [self.power_key_default],
                            'keep_order': True,
                            },
                        },
                    },
                'dtb_settings': {
                    'order': 3,
                    'name': 32506,
                    'not_supported': [],
                    'settings': {
                        'sys_led': {
                            'order': 1,
                            'name': 32519,
                            'InfoText': 789,
                            'value': '',
                            'xml_node': 'sys_led',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'red_led': {
                            'order': 2,
                            'name': 32527,
                            'InfoText': 789,
                            'value': '',
                            'xml_node': 'red_led',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'green_led': {
                            'order': 3,
                            'name': 32532,
                            'InfoText': 789,
                            'value': '',
                            'xml_node': 'green_led',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'spicc0': {
                            'order': 4,
                            'name': 32528,
                            'InfoText': 902,
                            'value': '',
                            'xml_node': 'spicc0',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'spicc1': {
                            'order': 5,
                            'name': 32528,
                            'InfoText': 902,
                            'value': '',
                            'xml_node': 'spicc1',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'remote_type': {
                            'order': 6,
                            'name': 32529,
                            'InfoText': 903,
                            'value': 'NEC',
                            'xml_node': 'remote_type',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'dvb': {
                            'order': 7,
                            'name': 32530,
                            'InfoText': 904,
                            'value': '',
                            'xml_node': 'dvb',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'emmc': {
                            'order': 8,
                            'name': 32525,
                            'InfoText': 900,
                            'value': '',
                            'xml_node': 'emmc',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            'dangerous': True,
                            },
                        'slowsdio': {
                            'order': 9,
                            'name': 32526,
                            'InfoText': 901,
                            'value': '',
                            'xml_node': 'slowsdio',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'int_ext_phy': {
                            'order': 10,
                            'name': 32531,
                            'InfoText': 905,
                            'value': '',
                            'xml_node': 'int_ext_phy',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'ip1001': {
                            'order': 11,
                            'name': 32533,
                            'InfoText': 906,
                            'value': '',
                            'xml_node': 'ip1001',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        'k_usb3_pcie': {
                            'order': 12,
                            'name': 32534,
                            'InfoText': 907,
                            'value': '',
                            'xml_node': 'k_usb3_pcie',
                            'action': 'set_k_usbpcie',
                            'type': 'multivalue',
                            },
                        'smartchip': {
                            'order': 13,
                            'name': 32535,
                            'InfoText': 908,
                            'value': '',
                            'xml_node': 'smartchip',
                            'action': 'set_value_xml',
                            'type': 'multivalue',
                            },
                        },
                    },
                'display': {
                    'order': 5,
                    'name': 32502,
                    'not_supported': [],
                    'settings': {
                        'vesa_enable': {
                            'order': 1,
                            'name': 32520,
                            'InfoText': 790,
                            'value': '0',
                            'action': 'set_vesa_enable',
                            'type': 'bool',
                            },
                        },
                    },
                'performance': {
                    'order': 6,
                    'name': 32503,
                    'not_supported': [],
                    'settings': {
                        'cpu_governor': {
                            'order': 1,
                            'name': 32521,
                            'InfoText': 791,
                            'value': '',
                            'action': 'set_cpu_governor',
                            'type': 'multivalue',
                            'values': ['ondemand', 'performance'],
                            },
                        'wifi_throughput': {
                            'order': 2,
                            'name': 32537,
                            'InfoText': 914,
                            'value': '0',
                            'hidden': 'true',
                            'action': 'set_wifi_throughput',
                            'type': 'bool',
                            },
                        },
                    },
                'hdd': {
                    'order': 7,
                    'name': 32505,
                    'not_supported': [],
                    'settings': {
                        'disk_park': {
                            'order': 1,
                            'name': 32522,
                            'InfoText': 792,
                            'value': '0',
                            'action': 'set_disk_park',
                            'type': 'bool',
                            },
                        'disk_park_time': {
                            'order': 2,
                            'name': 32523,
                            'InfoText': 793,
                            'value': '10',
                            'action': 'set_disk_park',
                            'type': 'text',
                            },
                        'disk_idle': {
                            'order': 3,
                            'name': 32524,
                            'InfoText': 794,
                            'value': '',
                            'action': 'set_disk_idle',
                            'type': 'multivalue',
                            'values': ['Disabled'],
                            },
                        'uas_enable': {
                            'order': 4,
                            'name': 32536,
                            'InfoText': 913,
                            'value': '0',
                            'action': 'set_uas_enable',
                            'type': 'bool',
                            },
                        },
                    },
                }

            self.oe.dbg_log('hardware::__init__', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::__init__', 'ERROR: (' + repr(e) + ')')

    def start_service(self):
        try:
            self.oe.dbg_log('hardware::start_service', 'enter_function', 0)
            self.load_values()
            if not 'hidden' in self.struct['fan']:
                self.initialize_fan()
            self.set_cpu_governor()
            self.set_disk_park()
            self.set_disk_idle()
            self.oe.dbg_log('hardware::start_service', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::start_service', 'ERROR: (' + repr(e) + ')')

    def stop_service(self):
        try:
            self.oe.dbg_log('hardware::stop_service', 'enter_function', 0)
            self.oe.dbg_log('hardware::stop_service', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::stop_service', 'ERROR: (' + repr(e) + ')')

    def do_init(self):
        try:
            self.oe.dbg_log('hardware::do_init', 'enter_function', 0)
            self.load_values()
            self.oe.dbg_log('hardware::do_init', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::do_init', 'ERROR: (' + repr(e) + ')')

    def exit(self):
        self.oe.dbg_log('hardware::exit', 'enter_function', 0)
        self.oe.set_busy(1)
        suppress_dialog = False
        xbmcDialog = xbmcgui.Dialog()
        if self.struct['power']['settings']['inject_bl301']['value'] == '1':
            if hardware.need_inject:
                IBL_Code = self.run_inject_bl301('-Y')

                if IBL_Code == 0:
                    self.load_values()
                    response = xbmcDialog.ok(self.oe._(33512), self.oe._(33517))
                    suppress_dialog = True
                elif IBL_Code == 1:
                    response = xbmcDialog.ok(self.oe._(33513), self.oe._(33520))
                    suppress_dialog = True
                elif IBL_Code == (-2 & 0xff):
                    response = xbmcDialog.ok(self.oe._(33514), self.oe._(33519))
                else:
                    response = xbmcDialog.ok(self.oe._(33514), self.oe._(33518) % IBL_Code)

                if IBL_Code != 0:
                    self.oe.dbg_log('hardware::set_bl301', 'ERROR: (%d)' % IBL_Code, 4)

        if hardware.check_for_reboot:
            ret = subprocess.call("/usr/lib/coreelec/dtb-xml", shell=True)
            if ret == 1 and not suppress_dialog:
                response = xbmcDialog.ok(self.oe._(33512), self.oe._(33523))

        hardware.need_inject = False
        hardware.check_for_reboot = False
        self.oe.set_busy(0)
        self.oe.dbg_log('hardware::exit', 'exit_function', 0)
        pass

    def check_compatibility(self):
        try:
            self.oe.dbg_log('hardware::check_compatibility', 'enter_function', 0)
            ret = False
            dtname = self.oe.execute('/usr/bin/dtname', get_result=1).rstrip('\x00\n')
            ret = any(substring in dtname for substring in self.struct['power']['compatible_model'])
            self.oe.dbg_log('hardware::check_compatibility', 'exit_function, ret: %s' % ret, 0)
        except Exception as e:
            self.oe.dbg_log('hardware::check_compatibility', 'ERROR: (' + repr(e) + ')')
        finally:
            return ret

    def get_SoC_id(self):
        try:
            self.oe.dbg_log('hardware::check_SoC', 'enter_function', 0)
            ret = 0xFF
            cpu_serial = [line for line in open("/proc/cpuinfo", 'r') if 'Serial' in line]
            cpu_id = [x.strip() for x in cpu_serial[0].split(':')][1]
            ret = int(cpu_id[:2], 16)
            self.oe.dbg_log('hardware::check_SoC', 'exit_function, ret: %s' % ret, 0)
        except Exception as e:
            self.oe.dbg_log('hardware::check_SoC', 'ERROR: (' + repr(e) + ')')
        finally:
            return ret

    def run_inject_bl301(self, parameter=''):
        try:
            self.oe.dbg_log('hardware::run_inject_bl301', 'enter_function, parameter: %s' % parameter, 0)
            IBL = subprocess.Popen(["/usr/sbin/inject_bl301", parameter], close_fds=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            IBL.wait()
            lines = IBL.stdout.readlines()
            if len(lines) > 0:
                f = open("/storage/inject_bl301.log",'w')
                f.writelines([line.decode('utf-8') for line in lines])
                f.close()
            self.oe.dbg_log('hardware::run_inject_bl301', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::run_inject_bl301', 'ERROR: (' + repr(e) + ')')
        finally:
            return IBL.returncode

    def get_sdio_devices(self):
        try:
            lines = ''
            self.oe.dbg_log('hardware::get_sdio_devices', 'enter_function', 0)
            if os.path.exists('/sys/bus/sdio/devices'):
                stream = os.popen('udevadm info /sys/bus/sdio/devices/* | grep SDIO_ID | cut -d= -f2')
                lines = stream.read()
            self.oe.dbg_log('hardware::get_sdio_devices', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::get_sdio_devices', 'ERROR: (' + repr(e) + ')')
        finally:
            return lines

    def inject_check_compatibility(self):
        try:
            self.oe.dbg_log('hardware::inject_check_compatibility', 'enter_function', 0)
            ret = False
            platform_version = platform.release().split('.')
            if int(platform_version[0]) >= 4 and int(platform_version[1]) >= 9 and \
                os.path.exists('/usr/sbin/inject_bl301'):
                if self.run_inject_bl301('-c') == 0:
                    ret = True
            self.oe.dbg_log('hardware::inject_check_compatibility', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::inject_check_compatibility', 'ERROR: (' + repr(e) + ')')
        finally:
            return ret

    def load_values(self):
        try:
            self.oe.dbg_log('hardware::load_values', 'enter_function', 0)
            self.load_wifi_throughput()
            self.load_power_key()
            hide_power_section = False

            if not os.path.exists('/sys/class/fan'):
                self.struct['fan']['hidden'] = 'true'
            else:
                value = self.oe.read_setting('hardware', 'fan_mode')
                if not value is None:
                    self.struct['fan']['settings']['fan_mode']['value'] = value
                value = self.oe.read_setting('hardware', 'fan_level')
                if not value is None:
                    self.struct['fan']['settings']['fan_level']['value'] = value

            if not os.path.exists('/run/use-meson-remote'):
                self.struct['dtb_settings']['settings']['remote_type']['hidden'] = 'true'
            else:
                if 'hidden' in self.struct['dtb_settings']['settings']['remote_type']:
                    del self.struct['dtb_settings']['settings']['remote_type']['hidden']
                self.fill_values_by_xml(self.struct['dtb_settings']['settings']['remote_type'])

            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['sys_led'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['red_led'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['green_led'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['spicc0'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['spicc1'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['dvb'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['emmc'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['slowsdio'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['int_ext_phy'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['ip1001'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['k_usb3_pcie'])
            self.fill_values_by_xml(self.struct['dtb_settings']['settings']['smartchip'])

            # check if Smartchip device is found
            if os.path.exists('/sys/bus/sdio/devices'):
                sdio_devices = self.get_sdio_devices().split('\n')
                if sdio_devices.count("02E7:9086") == 0:
                    self.struct['dtb_settings']['settings']['smartchip']['hidden'] = 'true'

            if not self.inject_check_compatibility():
                self.struct['power']['settings']['inject_bl301']['hidden'] = 'true'
                self.struct['power']['settings']['inject_bl301']['value'] = '0'
            else:
                if os.path.exists('/run/bl301_injected'):
                    hide_power_section = False
                    if 'hidden' in self.struct['power']['settings']['inject_bl301']:
                        del self.struct['power']['settings']['inject_bl301']['hidden']
                    self.struct['power']['settings']['inject_bl301']['value'] = '1'
                else:
                    self.struct['power']['settings']['inject_bl301']['value'] = '0'

            power_setting_visible = bool(int(self.struct['power']['settings']['inject_bl301']['value'])) or self.check_compatibility()

            if not power_setting_visible:
                self.struct['power']['settings']['remote_power']['hidden'] = 'true'
            else:
                hide_power_section = False
                if 'hidden' in self.struct['power']['settings']['remote_power']:
                    del self.struct['power']['settings']['remote_power']['hidden']

                remotewakeup = self.oe.get_config_ini('remotewakeup')

                remote_names = []
                remote_is_known = 0
                for remote_file in sorted(os.listdir('/storage/.config')):
                    if remote_file.endswith('.remotewakeup'):
                        f = open('/storage/.config/%s' % remote_file)
                        fl = f.readlines()
                        f.close()
                        custom_remote = {}
                        if not any(s for s in self.remotes if os.path.splitext(remote_file)[0] in s['name']):
                            custom_remote['name'] = os.path.splitext(remote_file)[0]
                            keys = ['remotewakeup', 'decode_type', 'remotewakeupmask']
                            for key in keys:
                                for i, line in enumerate(fl):
                                    regex = r"^[^#]*\b%s=([^#]*)#*" % (key)
                                    match = re.search(regex, line)
                                    if match:
                                        val = match.group(1).strip()
                                        regex = r"^[\'\"].*[\'\"]$"
                                        if re.search(regex, val):
                                            val = val[1:-1]
                                        custom_remote[key] = val
                                        break
                            self.remotes.append(custom_remote)

                for remote in self.remotes:
                  remote_names.append(remote["name"])
                  if remote["remotewakeup"] in remotewakeup:
                    self.struct['power']['settings']['remote_power']['value'] = remote["name"]
                    remote_is_known = 1

                if remotewakeup == '':
                    self.struct['power']['settings']['remote_power']['value'] = ''
                if remotewakeup != '' and remote_is_known == 0:
                    self.struct['power']['settings']['remote_power']['value'] = 'Custom'

                self.struct['power']['settings']['remote_power']['values'] = remote_names

                if os.access('/sys/class/bl301_manager/setup_bl301', os.W_OK):
                    setup_bl301 = open('/sys/class/bl301_manager/setup_bl301', 'w')
                    setup_bl301.write('1')
                    setup_bl301.close()

            wol = self.oe.get_config_ini('wol', '0')
            if any("stmmac" in s for s in os.listdir('/sys/bus/mdio_bus/drivers/RTL8211F Gigabit Ethernet')):
                hide_power_section = False
                if wol == '' or "0" in wol:
                    self.struct['power']['settings']['wol']['value'] = '0'
                if "1" in wol:
                    self.struct['power']['settings']['wol']['value'] = '1'
            else:
                self.struct['power']['settings']['wol']['hidden'] = 'true'
                if "1" in wol:
                    self.oe.set_config_ini("wol", "0")


            if not power_setting_visible or self.get_SoC_id() < 0x28:
                self.struct['power']['settings']['usbpower']['hidden'] = 'true'
            else:
                hide_power_section = False
                if 'hidden' in self.struct['power']['settings']['usbpower']:
                    del self.struct['power']['settings']['usbpower']['hidden']

                usbpower = self.oe.get_config_ini('usbpower', '0')
                if usbpower == '' or "0" in usbpower:
                    self.struct['power']['settings']['usbpower']['value'] = '0'
                if "1" in usbpower:
                    self.struct['power']['settings']['usbpower']['value'] = '1'

            if os.path.exists('/flash/vesa.enable'):
                self.struct['display']['settings']['vesa_enable']['value'] = '1'
            else:
                self.struct['display']['settings']['vesa_enable']['value'] = '0'

            cpu_clusters = ["", "cpu0/"]
            for cluster in cpu_clusters:
                sys_device = '/sys/devices/system/cpu/' + cluster + 'cpufreq/'
                if not os.path.exists(sys_device):
                    continue

                if os.path.exists(sys_device + 'scaling_available_governors'):
                    available_gov = self.oe.load_file(sys_device + 'scaling_available_governors')
                    self.struct['performance']['settings']['cpu_governor']['values'] = available_gov.split()

                value = self.oe.read_setting('hardware', 'cpu_governor')
                if value is None:
                    value = self.oe.load_file(sys_device + 'scaling_governor')

                self.struct['performance']['settings']['cpu_governor']['value'] = value

            value = self.oe.read_setting('hardware', 'disk_park')
            if not value is None:
                self.struct['hdd']['settings']['disk_park']['value'] = value

            value = self.oe.read_setting('hardware', 'disk_park_time')
            if not value is None:
                self.struct['hdd']['settings']['disk_park_time']['value'] = value
            else:
                self.struct['hdd']['settings']['disk_park_time']['value'] = '10'

            value = self.oe.read_setting('hardware', 'disk_idle')
            if value is None or value == '':
                value = 'Disabled'

            disk_idle_times_names = []
            self.struct['hdd']['settings']['disk_idle']['value'] = 'Disabled'
            for disk_idle_time in self.disk_idle_times:
              disk_idle_times_names.append(disk_idle_time["name"])
              if disk_idle_time["name"] in value:
                self.struct['hdd']['settings']['disk_idle']['value'] = disk_idle_time["name"]

            self.struct['hdd']['settings']['disk_idle']['values'] = disk_idle_times_names

            uas_setting = self.struct['hdd']['settings']['uas_enable']
            if (os.path.exists('/sys/bus/usb/drivers/uas/p3i_policy') or
                    glob.glob('/usr/lib/modules/*/uas/uas.ko')):
                uas_setting.pop('hidden', None)
            else:
                uas_setting['hidden'] = 'true'
            uas_setting['value'] = \
                '1' if os.path.exists('/storage/.config/uas.enabled') else '0'

            if hide_power_section:
                self.struct['power']['hidden'] = 'true'

            self.oe.dbg_log('hardware::load_values', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::load_values', 'ERROR: (' + repr(e) + ')')


    def initialize_fan(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::initialize_fan', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)
            if os.access('/sys/class/fan/enable', os.W_OK) and os.access('/sys/class/fan/mode', os.W_OK):
                if self.struct['fan']['settings']['fan_mode']['value'] == 'off':
                    fan_enable = open('/sys/class/fan/enable', 'w')
                    fan_enable.write('0')
                    fan_enable.close()
                if self.struct['fan']['settings']['fan_mode']['value'] == 'manual':
                    fan_enable = open('/sys/class/fan/enable', 'w')
                    fan_enable.write('1')
                    fan_enable.close()
                    fan_mode_ctl = open('/sys/class/fan/mode', 'w')
                    fan_mode_ctl.write('0')
                    fan_mode_ctl.close()
                    self.set_fan_level()
                if self.struct['fan']['settings']['fan_mode']['value'] == 'auto':
                    fan_enable = open('/sys/class/fan/enable', 'w')
                    fan_enable.write('1')
                    fan_enable.close()
                    fan_mode_ctl = open('/sys/class/fan/mode', 'w')
                    fan_mode_ctl.write('1')
                    fan_mode_ctl.close()
            self.oe.set_busy(0)
            self.oe.dbg_log('hardware::initialize_fan', 'exit_function', 0)
        except Exception as e:
            self.oe.set_busy(0)
            self.oe.dbg_log('hardware::initialize_fan', 'ERROR: (%s)' % repr(e), 4)

    def set_fan_level(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_fan_level', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)
            if os.access('/sys/class/fan/level', os.W_OK):
                if not self.struct['fan']['settings']['fan_level']['value'] is None and not self.struct['fan']['settings']['fan_level']['value'] == '':
                    fan_level_ctl = open('/sys/class/fan/level', 'w')
                    fan_level_ctl.write(self.struct['fan']['settings']['fan_level']['value'])
                    fan_level_ctl.close()
            self.oe.dbg_log('hardware::set_fan_level', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_fan_level', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_remote_power(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_remote_power', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

            for remote in self.remotes:
                if self.struct['power']['settings']['remote_power']['value'] == remote["name"]:
                    self.oe.set_config_ini("remotewakeup", "\'" + remote["remotewakeup"] + "\'")
                    self.oe.set_config_ini("decode_type", "\'" + remote["decode_type"] + "\'")
                    self.oe.set_config_ini("remotewakeupmask" , "\'" + remote["remotewakeupmask"] + "\'")

                    hardware.need_inject = True

            self.oe.dbg_log('hardware::set_remote_power', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_remote_power', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_bl301(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_bl301', 'enter_function', 0)
            self.oe.set_busy(1)

            xbmcDialog = xbmcgui.Dialog()

            if listItem.getProperty('value') == '1':
                ynresponse = xbmcDialog.yesno(self.oe._(33515), self.oe._(33516), yeslabel=self.oe._(33511), nolabel=self.oe._(32212))

                if ynresponse == 1:
                  IBL_Code = self.run_inject_bl301('-Y')

                  if IBL_Code == 0:
                    self.struct['power']['settings']['inject_bl301']['value'] = '1'
                    subprocess.call("touch /run/bl301_injected", shell=True)
                    self.load_values()
                    response = xbmcDialog.ok(self.oe._(33512), self.oe._(33517))
                  elif IBL_Code == 1:
                    response = xbmcDialog.ok(self.oe._(33513), self.oe._(33520))
                  elif IBL_Code == (-2 & 0xff):
                    response = xbmcDialog.ok(self.oe._(33514), self.oe._(33519))
                  else:
                    response = xbmcDialog.ok(self.oe._(33514), self.oe._(33518) % IBL_Code)

                  if IBL_Code != 0:
                    self.oe.dbg_log('hardware::set_bl301', 'ERROR: (%d)' % IBL_Code, 4)
            else:
                ynresponse = xbmcDialog.yesno(self.oe._(33515), self.oe._(33521), yeslabel=self.oe._(33511), nolabel=self.oe._(32212))

                if ynresponse == 1:

                    cpu_serial = [line for line in open("/proc/cpuinfo", 'r') if 'Serial' in line]
                    if cpu_serial != '':
                        filename = '/flash/{0}_bl301.bin'.format([x.strip() for x in cpu_serial[0].split(':')][1])
                        if os.path.exists(filename) and os.path.exists('/dev/bootloader'):
                            self.oe.dbg_log('hardware::set_bl301', 'write %s to /dev/bootloader' % filename, 0)
                            with open(filename, 'rb') as fr:
                                with open('/dev/bootloader', 'wb') as fw:
                                    fw.write(fr.read())
                            self.struct['power']['settings']['inject_bl301']['value'] = '0'
                            subprocess.call("rm -rf /run/bl301_injected", shell=True)
                            self.load_values()
                            response = xbmcDialog.ok(self.oe._(33512), self.oe._(33522))

            self.oe.dbg_log('hardware::set_bl301', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_bl301', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_wol(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_wol', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

                if self.struct['power']['settings']['wol']['value'] == '1':
                    self.oe.set_config_ini("wol", "1")
                else:
                    self.oe.set_config_ini("wol", "0")

                hardware.need_inject = True

            self.oe.dbg_log('hardware::set_wol', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_wol', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_usbpower(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_usbpower', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

                if self.struct['power']['settings']['usbpower']['value'] == '1':
                    self.oe.set_config_ini("usbpower", "1")
                else:
                    self.oe.set_config_ini("usbpower", "0")

                hardware.need_inject = True

            self.oe.dbg_log('hardware::set_usbpower', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_usbpower', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def load_power_key(self):
        setting = self.struct['power']['settings']['power_key']
        setting['value'] = self.read_power_key()
        setting['values'] = ['%s###%s' % (self.oe._(label), action)
                             for action, label, _ in self.power_key_actions
                             if action != 'suspend' or setting['value'] == 'suspend'
                             or self.can_suspend()]

    def can_suspend(self):
        try:
            with open(self.power_state) as state:
                states = state.read().split()
        except (OSError, ValueError):
            return False
        return 'mem' in states or 'freeze' in states

    def read_power_key(self):
        actions = [action for action, _, _ in self.power_key_actions]
        try:
            with open(self.power_key_logind_conf) as conf:
                for line in conf:
                    key, _, value = line.strip().partition('=')
                    if key.strip() == 'HandlePowerKey' and value.strip() in actions:
                        return value.strip()
        except (OSError, ValueError):
            pass
        return self.power_key_default

    def write_power_key(self, action):
        kodi_actions = {logind: kodi for logind, _, kodi in self.power_key_actions}
        if action not in kodi_actions:
            raise ValueError('unsupported power key action %r' % action)
        kodi = kodi_actions[action]
        files = {self.power_key_logind_conf: None, self.power_key_keymap: None}
        if kodi is not None:
            files[self.power_key_logind_conf] = (
                '# Written by CoreELEC Settings > Hardware > Power\n'
                '[Login]\nHandlePowerKey=%s\n' % action).encode('utf-8')
            files[self.power_key_keymap] = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!-- Written by CoreELEC Settings > Hardware > Power -->\n'
                '<keymap>\n  <global>\n'
                '    <keyboard>\n      <power>%s</power>\n    </keyboard>\n'
                '    <remote>\n      <power>%s</power>\n    </remote>\n'
                '  </global>\n</keymap>\n' % (kodi, kodi)).encode('utf-8')
        previous = {path: self.read_file(path) for path in files}
        try:
            for path, content in files.items():
                self.replace_file(path, content)
        except Exception:
            for path, content in previous.items():
                try:
                    self.replace_file(path, content)
                except OSError:
                    pass
            raise

    @staticmethod
    def read_file(path):
        # Bytes, so a damaged file can still be snapshotted and replaced.
        try:
            with open(path, 'rb') as current:
                return current.read()
        except FileNotFoundError:
            return None

    @staticmethod
    def replace_file(path, content):
        if content is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'wb') as new:
            new.write(content)
        os.replace(tmp, path)

    def set_power_key(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_power_key', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                # Save the choice only once both override files are in place.
                self.write_power_key(listItem.getProperty('value'))
                self.set_value(listItem)
                if subprocess.call(['systemctl', 'reload', 'systemd-logind']) != 0:
                    self.oe.dbg_log('hardware::set_power_key',
                                    'systemd-logind reload failed; the action applies '
                                    'to logind after a restart', 4)
                xbmc.executebuiltin('Action(reloadkeymaps)')
            self.oe.dbg_log('hardware::set_power_key', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_power_key', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_vesa_enable(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_vesa_enable', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

                if self.struct['display']['settings']['vesa_enable']['value'] == '1':
                  ret = subprocess.call("mount -o remount,rw /flash", shell=True)
                  ret = subprocess.call("touch /flash/vesa.enable", shell=True)
                  ret = subprocess.call("mount -o remount,ro /flash", shell=True)
                else:
                  if os.path.exists("/flash/vesa.enable"):
                    ret = subprocess.call("mount -o remount,rw /flash", shell=True)
                    os.remove("/flash/vesa.enable")
                    ret = subprocess.call("mount -o remount,ro /flash", shell=True)

            self.oe.dbg_log('hardware::set_vesa_enable', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_vesa_enable', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def load_wifi_throughput(self):
        setting = self.struct['performance']['settings']['wifi_throughput']
        setting['hidden'] = 'true'
        try:
            active = wifi_profile.active_value()
            if active is not None:
                setting['value'] = wifi_profile.saved_value(active)
                setting.pop('hidden', None)
        except (OSError, ValueError) as error:
            self.oe.dbg_log('hardware::load_wifi_throughput', 'ERROR: (%s)' % error, 4)

    def set_wifi_throughput(self, listItem=None):
        if listItem is None or wifi_profile.active_value() is None:
            return
        self.oe.set_busy(1)
        try:
            value = listItem.getProperty('value')
            wifi_profile.save_value(value)
            self.struct['performance']['settings']['wifi_throughput']['value'] = value
            xbmcgui.Dialog().ok(self.oe._(33512), self.oe._(33534))
        except (OSError, ValueError) as error:
            self.oe.dbg_log('hardware::set_wifi_throughput', 'ERROR: (%s)' % error, 4)
            xbmcgui.Dialog().ok(self.oe._(33512), self.oe._(33535))
        finally:
            self.oe.set_busy(0)

    def set_cpu_governor(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_cpu_governor', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

            value = self.struct['performance']['settings']['cpu_governor']['value']
            if not value is None and not value == '':
                cpu_clusters = ["", "cpu0/", "cpu4/"]
                for cluster in cpu_clusters:
                    sys_device = '/sys/devices/system/cpu/' + cluster + 'cpufreq/scaling_governor'
                    if os.access(sys_device, os.W_OK):
                        cpu_governor_ctl = open(sys_device, 'w')
                        cpu_governor_ctl.write(value)
                        cpu_governor_ctl.close()

            self.oe.dbg_log('hardware::set_cpu_governor', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_cpu_governor', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_disk_park(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_disk_park', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

            if self.struct['hdd']['settings']['disk_park']['value'] == '1':
                value = self.struct['hdd']['settings']['disk_park_time']['value']
                subprocess.call(("echo -e 'PARK_HDD=\"yes\"\nPARK_WAIT=\"%s\"' > /run/disk-park.dat") % value, shell=True)
            else:
                subprocess.call("rm -rf /run/disk-park.dat", shell=True)

            self.oe.dbg_log('hardware::set_disk_park', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_disk_park', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_disk_idle(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_disk_idle', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

            subprocess.call("killall hd-idle &> /dev/null", shell=True)
            if not self.struct['hdd']['settings']['disk_idle']['value'] == 'Disabled':
                for disk_idle_time in self.disk_idle_times:
                    if self.struct['hdd']['settings']['disk_idle']['value'] == disk_idle_time["name"]:
                        subprocess.call(("hd-idle -i %s") % disk_idle_time["value"], shell=True)

            self.oe.dbg_log('hardware::set_disk_idle', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_disk_idle', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_uas_enable(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_uas_enable', 'enter_function', 0)
            self.oe.set_busy(1)
            if listItem is None:
                return

            self.set_value(listItem)
            marker = '/storage/.config/uas.enabled'

            if self.struct['hdd']['settings']['uas_enable']['value'] == '1':
                open(marker, 'a').close()
            else:
                if os.path.exists(marker):
                    os.remove(marker)

            xbmcgui.Dialog().ok(self.oe._(33512), self.oe._(33531))
            self.oe.dbg_log('hardware::set_uas_enable', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_uas_enable', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_k_usbpcie(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_k_usbpcie', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                self.set_value(listItem)

                usb_pcie_switch_mode = open('/sys/class/mcu/usb_pcie_switch_mode', 'w')
                if self.struct['dtb_settings']['settings']['k_usb3_pcie']['value'] == 'USB3':
                    usb_pcie_switch_mode.write('0')
                if self.struct['dtb_settings']['settings']['k_usb3_pcie']['value'] == 'PCIE':
                    usb_pcie_switch_mode.write('1')
                usb_pcie_switch_mode.close()

                self.oe.set_dtbxml_value(listItem.getProperty('entry'), listItem.getProperty('value'))
                hardware.check_for_reboot = True
            self.oe.dbg_log('hardware::set_k_usbpcie', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_k_usbpcie', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def load_menu(self, focusItem):
        try:
            self.oe.dbg_log('hardware::load_menu', 'enter_function', 0)
            self.oe.winOeMain.build_menu(self.struct)
            self.oe.dbg_log('hardware::load_menu', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::load_menu', 'ERROR: (' + repr(e) + ')')

    def set_value_xml(self, listItem=None):
        try:
            self.oe.dbg_log('hardware::set_value_xml', 'enter_function', 0)
            self.oe.set_busy(1)
            if not listItem == None:
                num = random.randint(1000, 9999)
                response = str(num)
                if 'dangerous' in self.struct[listItem.getProperty('category')]['settings'][listItem.getProperty('entry')]:
                    xbmcDialog = xbmcgui.Dialog()
                    response = xbmcDialog.input(self.oe._(33524) % str(num), type=xbmcgui.INPUT_NUMERIC)
                if str(num) == response:
                    self.set_value(listItem)
                    self.oe.set_dtbxml_value(listItem.getProperty('entry'), listItem.getProperty('value'))
                    hardware.check_for_reboot = True
            self.oe.dbg_log('hardware::set_value_xml', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_value_xml', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def fill_values_by_xml(self, var):
        try:
            self.oe.dbg_log('hardware::fill_values_by_xml', 'enter_function', 0)
            self.oe.set_busy(1)
            values = self.oe.get_dtbxml_multivalues(var['xml_node'])
            value = self.oe.get_dtbxml_value(var['xml_node'])
            if not values is None and not value is None:
                if not value == 'migrated':
                    if 'hidden' in var:
                        del var['hidden']
                    var['values'] = values
                    var['value'] = value
                else:
                    var['hidden'] = 'true'
            else:
                self.oe.dbg_log('hardware::fill_values_by_xml', '"%s" could not be read from dtb.xml' % var['xml_node'], 0)
            self.oe.dbg_log('hardware::fill_values_by_xml', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::fill_values_by_xml', 'ERROR: (%s)' % repr(e), 4)
        finally:
            self.oe.set_busy(0)

    def set_value(self, listItem):
        try:
            self.oe.dbg_log('hardware::set_value', 'enter_function', 0)
            self.struct[listItem.getProperty('category')]['settings'][listItem.getProperty('entry')]['value'] = listItem.getProperty('value')
            self.oe.write_setting('hardware', listItem.getProperty('entry'), str(listItem.getProperty('value')))
            self.oe.dbg_log('hardware::set_value', 'exit_function', 0)
        except Exception as e:
            self.oe.dbg_log('hardware::set_value', 'ERROR: (' + repr(e) + ')')
