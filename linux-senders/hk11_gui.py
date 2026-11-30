"""Desktop front end for the existing HK11 session, with an offline demo."""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)
from qasync import QEventLoop
from PIL import Image

from hk11_cli import redact_serial
from hk11_transport import DeviceNotFound, Hk11Session, NoControlCharacteristic

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT))

from hk11_barrage import encode_tiled, render
from hk11_dial import build as build_face
from hk11_face_editor import FaceEditor

STYLE = """
QWidget { background: #1b252c; color: #e8f1f4; font-size: 14px; }
QWidget#header, QWidget#rail { background: #172128; }
QFrame#card, QFrame#card QLabel { background: #25333c; }
QFrame#card { border: 1px solid #354852; border-radius: 13px; }
QLabel#brand { font-size: 19px; font-weight: 700; }
QLabel#heading { font-size: 25px; font-weight: 700; }
QLabel#cardTitle { font-size: 17px; font-weight: 600; }
QFrame#card QLabel#battery { font-size: 58px; font-weight: 700; color: #75d6ec; }
QLabel[tone="muted"], QFrame#card QLabel[tone="muted"] { color: #acbec8; }
QLabel#badge { background: #2b3942; color: #c4d2db; border-radius: 12px; padding: 6px 12px; }
QLabel#badge[connected="true"] { background: #194435; color: #9ce6b8; }
QPushButton { background: #354750; border: 1px solid #4b626d; border-radius: 8px;
              padding: 8px 13px; min-height: 22px; }
QPushButton:hover { background: #405965; }
QPushButton#primary { background: #236a81; border-color: #438da2; font-weight: 600; }
QPushButton#primary:hover { background: #2b7c95; }
QPushButton#nav { text-align: left; background: transparent; border-color: transparent; }
QPushButton#nav:hover { background: #243841; }
QPushButton#nav:checked { background: #274754; border-color: #375a68; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border: 1px solid #82d9ec; }
QPushButton:disabled, QComboBox:disabled { color: #97a8b2; background: #2b3942; }
QLineEdit, QComboBox, QPlainTextEdit { background: #1b272e; border: 1px solid #4b626d;
                                      border-radius: 8px; padding: 8px; }
QScrollArea { border: none; }
"""


def label(text: str, name: str = '', *, muted: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    if muted:
        widget.setProperty('tone', 'muted')
    return widget


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(10)
    return frame, layout


class Hk11Window(QMainWindow):
    def __init__(self, session_factory=Hk11Session, address: str = '', *, demo: bool = False):
        super().__init__()
        self.session_factory = session_factory
        self.session = None
        self.task = None
        self.closing = False
        self.allow_close = False
        self.closed = asyncio.Event()
        self.serial = None
        self.reveal_serial = False
        self.setWindowTitle('HK11 PRO-A Controller')
        self.setMinimumSize(780, 490)
        self.resize(1060, 630)
        self.setStyleSheet(STYLE)

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QWidget()
        header.setObjectName('header')
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(20, 12, 20, 12)
        header_row.addWidget(label('HK11 PRO-A Controller', 'brand'))
        header_row.addStretch()
        if demo:
            header_row.addWidget(label('Offline demo', muted=True))
        self.badge = label('Disconnected', 'badge')
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_row.addWidget(self.badge)
        outer.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        rail = QWidget()
        rail.setObjectName('rail')
        rail.setFixedWidth(166)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(10, 18, 10, 12)
        nav.setSpacing(5)
        body.addWidget(rail)
        pages = QStackedWidget()
        pages.setMinimumWidth(0)
        body.addWidget(pages, 1)

        group = QButtonGroup(self)
        self.device_buttons = []
        for title, build in (
            ('Dashboard', self.build_dashboard),
            ('Device Info', self.build_device_info),
            ('Features', self.build_features),
            ('Watch Faces', self.build_watch_faces),
            ('Scrolling Text', self.build_barrage),
            ('Logs', self.build_logs),
        ):
            page = QWidget()
            page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            layout = QVBoxLayout(page)
            layout.setContentsMargins(23, 20, 23, 22)
            layout.setSpacing(14)
            layout.addWidget(label(title, 'heading'))
            build(layout, address)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            index = pages.addWidget(scroll)
            button = QPushButton(title, objectName='nav', checkable=True)
            group.addButton(button, index)
            nav.addWidget(button)
        group.button(0).setChecked(True)
        group.idClicked.connect(pages.setCurrentIndex)
        nav.addStretch()
        self.sync_controls()
        self.connection_monitor = QTimer(self)
        self.connection_monitor.timeout.connect(self.check_connection)
        self.connection_monitor.start(1000)

    def build_dashboard(self, layout, address):
        cards = QHBoxLayout()
        cards.setSpacing(14)
        cards.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addLayout(cards)

        battery_card, battery_layout = card()
        cards.addWidget(battery_card, 3, Qt.AlignmentFlag.AlignTop)
        battery_layout.addWidget(label('Battery', 'cardTitle'))
        self.battery = label('—', 'battery')
        battery_layout.addWidget(self.battery)
        self.battery_status = label('Connect the watch to receive a battery report.', muted=True)
        battery_layout.addWidget(self.battery_status)
        self.find = QPushButton('Find Device', objectName='primary')
        self.find.clicked.connect(lambda: self.start(self.find_watch))
        self.device_buttons.append(self.find)
        battery_layout.addWidget(self.find, alignment=Qt.AlignmentFlag.AlignLeft)

        self.notify_text = QLineEdit(placeholderText='Notification body')
        self.notify_text.setAccessibleName('Notification body')
        self.notify_text.returnPressed.connect(lambda: self.start(self.send_notification))
        battery_layout.addWidget(self.notify_text)
        self.notify = QPushButton('Send notification')
        self.notify.setToolTip('Sends one notification to the watch as title "PC".')
        self.notify.clicked.connect(lambda: self.start(self.send_notification))
        self.device_buttons.append(self.notify)
        battery_layout.addWidget(self.notify, alignment=Qt.AlignmentFlag.AlignLeft)
        self.notify_status = label('Sent as "PC"; the watch splits on the first colon.', muted=True)
        battery_layout.addWidget(self.notify_status)

        connection, controls = card()
        cards.addWidget(connection, 2, Qt.AlignmentFlag.AlignTop)
        controls.addWidget(label('Watch connection', 'cardTitle'))
        preview_path = PROJECT_ROOT / 'examples' / 'ember_preview.png'
        preview = QPixmap(str(preview_path))
        if not preview.isNull():
            watch = label('')
            watch.setPixmap(preview.scaledToHeight(105, Qt.TransformationMode.SmoothTransformation))
            watch.setToolTip('Reference face illustration')
            controls.addWidget(watch, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.address = QLineEdit(address, placeholderText='AA:BB:CC:DD:EE:FF')
        self.address_label = label('BLE address')
        self.address_label.setBuddy(self.address)
        self.address.setAccessibleName('BLE address')
        self.address.returnPressed.connect(lambda: self.start(self.connect_or_disconnect))
        controls.addWidget(self.address_label)
        controls.addWidget(self.address)
        self.scan_results = QComboBox()
        self.scan_results.setAccessibleName('Discovered watches')
        self.scan_results.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scan_results.setMinimumContentsLength(10)
        self.scan_results.hide()
        self.scan_results.activated.connect(self.select_device)
        controls.addWidget(self.scan_results)
        actions = QHBoxLayout()
        self.scan = QPushButton('Scan')
        self.scan.clicked.connect(lambda: self.start(self.scan_for_devices))
        self.connect = QPushButton('Connect', objectName='primary')
        self.connect.clicked.connect(lambda: self.start(self.connect_or_disconnect))
        actions.addWidget(self.scan)
        actions.addWidget(self.connect)
        controls.addLayout(actions)
        self.connection_status = label('Disconnect Wearfit before connecting.', muted=True)
        controls.addWidget(self.connection_status)
        layout.addStretch()

    def build_device_info(self, layout, _address):
        panel, fields = card()
        layout.addWidget(panel)
        fields.addWidget(label('Serial number', 'cardTitle'))
        self.serial_label = label('Unknown')
        self.serial_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fields.addWidget(self.serial_label)
        row = QHBoxLayout()
        self.read_serial = QPushButton('Read serial')
        self.read_serial.clicked.connect(lambda: self.start(self.request_serial))
        self.device_buttons.append(self.read_serial)
        self.reveal = QPushButton('Reveal serial')
        self.reveal.clicked.connect(self.toggle_serial)
        row.addWidget(self.read_serial)
        row.addWidget(self.reveal)
        row.addStretch()
        fields.addLayout(row)
        self.serial_status = label('', muted=True)
        fields.addWidget(self.serial_status)
        layout.addStretch()

    def build_features(self, layout, _address):
        clock_card, clock = card()
        layout.addWidget(clock_card)
        clock.addWidget(label('Clock format', 'cardTitle'))
        self.clock_status = label('Current format is unknown.', muted=True)
        clock.addWidget(self.clock_status)
        clock_row = QHBoxLayout()
        self.clock_choice = QComboBox()
        self.clock_choice.setAccessibleName('Clock format to set')
        self.clock_choice.addItem('12-hour', True)
        self.clock_choice.addItem('24-hour', False)
        self.clock_choice.setCurrentIndex(-1)
        self.clock_choice.setPlaceholderText('Choose a format')
        self.clock_choice.currentIndexChanged.connect(self.sync_controls)
        self.set_clock = QPushButton('Set format', objectName='primary')
        self.set_clock.clicked.connect(lambda: self.start(self.set_clock_format))
        clock_row.addWidget(self.clock_choice)
        clock_row.addWidget(self.set_clock)
        clock_row.addStretch()
        clock.addLayout(clock_row)

        nav_card, nav = card()
        layout.addWidget(nav_card)
        nav.addWidget(label('Navigation status', 'cardTitle'))
        nav.addWidget(label('Reply fields are undecoded. This query does not start or indicate route guidance.', muted=True))
        self.nav_reply = label('')
        self.nav_reply.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        nav.addWidget(self.nav_reply)
        navigation = QPushButton('Query status')
        navigation.clicked.connect(lambda: self.start(self.request_navigation))
        self.device_buttons.append(navigation)
        nav.addWidget(navigation, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()

    def build_logs(self, layout, _address):
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(250)
        self.logs.setAccessibleName('Session activity')
        layout.addWidget(self.logs, 1)

    def build_watch_faces(self, layout, _address):
        tabs = QTabWidget()
        layout.addWidget(tabs)
        self.face_editor = FaceEditor(PROJECT_ROOT, self.preview_image)
        tabs.addTab(self.face_editor, 'Face studio')
        digital = QWidget()
        self.build_digital_face(QVBoxLayout(digital))
        tabs.addTab(digital, 'Quick digital builder')

    def build_digital_face(self, layout):
        panel, fields = card()
        layout.addWidget(panel)
        fields.addWidget(label('Digital face builder', 'cardTitle'))
        fields.addWidget(label('Preview a 320 × 385 background and ten stacked 41 × 55 digits. Export a .bin for the Android installer.', muted=True))
        self.face_paths = {
            'background': PROJECT_ROOT / 'examples' / 'ember_background.png',
            'digits': PROJECT_ROOT / 'examples' / 'ember_digits.png',
        }
        self.face_filenames = {}
        for key, title in (('background', 'Background'), ('digits', 'Digit strip')):
            row = QHBoxLayout()
            button = QPushButton(f'Choose {title.lower()}…')
            button.clicked.connect(lambda _checked, asset=key: self.choose_face_asset(asset))
            filename = label(self.face_paths[key].name, muted=True)
            self.face_filenames[key] = filename
            row.addWidget(button)
            row.addWidget(filename, 1)
            fields.addLayout(row)
        self.face_preview = label('')
        fields.addWidget(self.face_preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.face_status = label('', muted=True)
        fields.addWidget(self.face_status)
        self.face_export = QPushButton('Export watch face…', objectName='primary')
        self.face_export.clicked.connect(self.export_face)
        fields.addWidget(self.face_export, alignment=Qt.AlignmentFlag.AlignLeft)
        self.refresh_face_preview()
        layout.addStretch()

    def choose_face_asset(self, key):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose PNG', '', 'PNG images (*.png)')
        if path:
            self.face_paths[key] = Path(path)
            self.face_filenames[key].setText(Path(path).name)
            self.refresh_face_preview()

    def face_images(self):
        with Image.open(self.face_paths['background']) as background, Image.open(self.face_paths['digits']) as digits:
            if background.size != (320, 385) or digits.size != (41, 550):
                raise ValueError('Use a 320 × 385 background and a 41 × 550 digit strip.')
            return background.convert('RGBA'), digits.convert('RGBA')

    @staticmethod
    def preview_image(image, width, height):
        buffer = BytesIO()
        image.save(buffer, 'PNG')
        pixmap = QPixmap()
        pixmap.loadFromData(buffer.getvalue())
        return pixmap.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)

    def refresh_face_preview(self):
        try:
            background, digits = self.face_images()
        except (OSError, ValueError):
            self.face_preview.clear()
            self.face_status.setText('Choose a readable 320 × 385 background and 41 × 550 digit strip.')
            self.face_export.setEnabled(False)
            return
        for x, digit in zip((62, 103, 176, 217), (1, 0, 0, 8)):
            background.alpha_composite(digits.crop((0, digit * 55, 41, digit * 55 + 55)), (x, 147))
        self.face_preview.setPixmap(self.preview_image(background, 192, 230))
        self.face_status.clear()
        self.face_export.setEnabled(True)

    def export_face(self):
        filename, _ = QFileDialog.getSaveFileName(self, 'Export watch face', 'hk11-face.bin', 'Watch faces (*.bin)')
        if filename:
            path = Path(filename)
            try:
                build_face(*self.face_images(), path)
            except (OSError, ValueError):
                self.face_status.setText('Could not export the watch face. Check the images and destination.')
            else:
                self.face_status.setText(f'Saved {path.name}')

    def build_barrage(self, layout, _address):
        panel, fields = card()
        layout.addWidget(panel)
        fields.addWidget(label('Send a scrolling message', 'cardTitle'))
        self.barrage_text = QLineEdit(placeholderText='Enter a short, single-line message')
        self.barrage_text.setAccessibleName('Scrolling message')
        self.barrage_text.setMaxLength(256)
        self.barrage_text.textChanged.connect(self.refresh_barrage)
        fields.addWidget(self.barrage_text)
        self.barrage_preview = label('')
        fields.addWidget(self.barrage_preview, alignment=Qt.AlignmentFlag.AlignLeft)
        self.barrage_status = label('Use a short message for the first transfer.', muted=True)
        fields.addWidget(self.barrage_status)
        self.barrage_send = QPushButton('Send to Watch', objectName='primary')
        self.barrage_send.clicked.connect(lambda: self.start(self.send_barrage))
        fields.addWidget(self.barrage_send, alignment=Qt.AlignmentFlag.AlignLeft)
        self.barrage_image = None
        layout.addStretch()

    def refresh_barrage(self, text):
        self.barrage_image = None
        try:
            if text.strip():
                self.barrage_image = render(text)
        except ValueError as error:
            self.barrage_status.setText(str(error))
        except OSError:
            self.barrage_status.setText('Install Noto Sans to preview and send scrolling text.')
        else:
            self.barrage_status.setText('Ready to send.' if self.barrage_image else 'Enter a message to preview it.')
        self.barrage_preview.clear()
        if self.barrage_image:
            self.barrage_preview.setPixmap(self.preview_image(self.barrage_image, 500, 96))
        self.sync_controls()

    async def send_barrage(self):
        self.barrage_status.setText('Preparing the scrolling bitmap…')
        try:
            data = await asyncio.to_thread(encode_tiled, self.barrage_image)
            await self.session.send_barrage(
                data, self.barrage_text.text(),
                lambda done, total: self.barrage_status.setText(f'Watch acknowledged block {done} of {total}.'),
            )
        except Exception:
            message = 'Transfer failed. Check the watch display before trying again.'
        else:
            message = 'Transfer completed. Check the watch display.'
        self.barrage_status.setText(message)
        self.log(message)

    def log(self, message: str):
        self.logs.appendPlainText(f'{datetime.now():%H:%M:%S}  {message}')
        self.statusBar().showMessage(message, 8000)

    def sync_controls(self, *_args):
        if not hasattr(self, 'logs'):
            return
        connected = self.session is not None
        ready = self.task is None and not self.closing
        for button in self.device_buttons:
            button.setEnabled(connected and ready)
        self.set_clock.setEnabled(connected and ready and self.clock_choice.currentIndex() >= 0)
        self.reveal.setEnabled(connected and self.serial is not None and ready)
        self.connect.setEnabled(ready)
        self.scan.setEnabled(ready and not connected)
        self.address.setEnabled(ready and not connected)
        self.scan_results.setEnabled(ready and not connected)
        self.address_label.setVisible(not connected)
        self.address.setVisible(not connected)
        self.scan.setVisible(not connected)
        self.scan_results.setVisible(not connected and self.scan_results.count() > 0)
        self.clock_choice.setEnabled(ready and connected)
        self.barrage_text.setEnabled(ready)
        self.barrage_send.setEnabled(connected and ready and self.barrage_image is not None)
        self.connect.setText('Disconnect' if connected else 'Connect')

    def set_badge(self, text, connected=False):
        self.badge.setText(text)
        self.badge.setProperty('connected', connected)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def start(self, operation):
        if self.task is None and not self.closing:
            self.task = asyncio.create_task(self.run_operation(operation))
            self.sync_controls()

    async def run_operation(self, operation):
        try:
            await operation()
        except Exception:
            self.log('Unexpected session error.')
        finally:
            self.task = None
            self.sync_controls()

    def select_device(self, index):
        address = self.scan_results.itemData(index)
        if address:
            self.address.setText(address)

    async def scan_for_devices(self):
        self.scan_results.clear()
        self.scan_results.hide()
        self.connection_status.setText('Scanning for HK11 PRO watches…')
        session = self.session_factory()
        try:
            try:
                devices = await session.scan()
            finally:
                await session.close()
        except Exception:
            self.connection_status.setText('Scan failed. Check that Bluetooth is powered on.')
            self.log('Watch scan failed.')
            return
        if not devices:
            self.connection_status.setText('No HK11 PRO watches found.')
            self.log('Watch scan found no matching devices.')
            return
        self.scan_results.addItem('Choose a discovered watch', None)
        for device in devices:
            self.scan_results.addItem(f'{device.name or "HK11 PRO"} · {device.address}', device.address)
        self.scan_results.show()
        self.connection_status.setText('Choose a watch, then connect.')
        self.log(f'Watch scan found {len(devices)} matching device(s).')

    async def connect_or_disconnect(self):
        if self.session is not None:
            await self.disconnect()
            return
        address = self.address.text().strip()
        if not address:
            self.connection_status.setText('Enter a BLE address or scan for the watch.')
            return
        self.set_badge('Connecting…')
        self.connection_status.setText('Connecting to the watch…')
        session = self.session_factory()
        try:
            await session.connect(address)
        except Exception as error:
            try:
                await session.close()
            finally:
                self.set_badge('Disconnected')
                if isinstance(error, DeviceNotFound):
                    message = 'Watch unavailable. Check the address and disconnect Wearfit.'
                elif isinstance(error, NoControlCharacteristic):
                    message = 'Watch control service unavailable. Let the watch settle and scan again.'
                else:
                    message = 'Connection failed. Check Bluetooth and try again.'
                self.connection_status.setText(message)
                self.log(message)
            return

        self.session = session
        if self.closing:
            return
        self.set_badge('Connected', True)
        self.connection_status.setText('Connected to the watch.')
        self.log('Watch connected.')
        self.battery_status.setText('Waiting for a battery report…')
        try:
            await session.start_battery_listener(self.on_battery)
        except Exception:
            self.battery_status.setText('Battery listener unavailable. Reconnect to retry.')
            self.log('Could not subscribe to battery reports.')

    def on_battery(self, percentage):
        if self.session is not None and not self.closing:
            self.battery.setText(f'{percentage}%')
            self.battery_status.setText(f'Updated {datetime.now():%H:%M:%S}')
            self.log(f'Battery report received: {percentage}%.')

    def check_connection(self):
        if self.session is not None and not self.session.is_connected:
            self.start(self.connection_lost)

    async def connection_lost(self):
        await self.disconnect()
        self.connection_status.setText('Watch connection lost. Reconnect when ready.')
        self.log('Watch connection lost.')

    async def disconnect(self):
        session, self.session = self.session, None
        try:
            if session is not None:
                self.set_badge('Disconnecting…')
                await session.close()
                self.log('Watch session closed.')
        except Exception:
            self.log('Watch session cleanup failed.')
        finally:
            self.set_badge('Disconnected')
            self.connection_status.setText('You can reconnect Wearfit now.')
            self.battery.setText('—')
            self.battery_status.setText('Connect the watch to receive a battery report.')
            self.serial = None
            self.reveal_serial = False
            self.update_serial()
            self.serial_status.clear()
            self.nav_reply.clear()
            self.clock_choice.setCurrentIndex(-1)
            self.clock_status.setText('Current format is unknown.')

    async def find_watch(self):
        self.log(await self.perform(self.session.find_device, 'Find Device command submitted.',
                                    'Find Device command failed.'))

    async def request_serial(self):
        self.serial_status.setText('Waiting for serial reply…')
        try:
            self.serial = await self.session.read_serial()
        except Exception:
            self.serial_status.setText('Could not read the serial number.')
            self.log('Serial read failed.')
            return
        self.reveal_serial = False
        self.update_serial()
        self.serial_status.clear()
        self.log('Serial reply received.')

    def toggle_serial(self):
        self.reveal_serial = not self.reveal_serial
        self.update_serial()

    def update_serial(self):
        shown = 'Unknown'
        if self.serial is not None:
            shown = self.serial if self.reveal_serial else redact_serial(self.serial)
        self.serial_label.setText(shown)
        self.reveal.setText('Hide serial' if self.reveal_serial else 'Reveal serial')

    async def request_navigation(self):
        self.nav_reply.setText('Waiting for navigation status…')
        try:
            reply = await self.session.navigation_status()
        except Exception:
            self.nav_reply.setText('Could not read navigation status.')
            self.log('Navigation status query failed.')
            return
        self.nav_reply.setText(reply.raw.hex(' '))
        self.log('Navigation status reply received.')

    async def send_notification(self):
        body = self.notify_text.text().strip()
        if not body:
            self.notify_status.setText('Type a message first.')
            return
        try:
            result = await self.session.send_notification('PC', body)
        except Exception:
            message = 'Notification could not be sent. Check the connection.'
        else:
            note = (f', cut {result.truncated} characters to fit the 200-byte body limit'
                    if result.truncated else '')
            message = f'Submitted ({result.writes} writes{note}). Check the watch.'
            self.notify_text.clear()
        self.notify_status.setText(message)
        self.log(message)

    async def set_clock_format(self):
        message = await self.perform(
            lambda: self.session.clock_format(self.clock_choice.currentData()),
            'Format submitted. Verify on the watch face.',
            'Clock format could not be confirmed. Check the watch before retrying.',
        )
        self.clock_status.setText(message)
        self.log(message)

    @staticmethod
    async def perform(operation, success, failure):
        try:
            await operation()
        except Exception:
            return failure
        return success

    def closeEvent(self, event: QCloseEvent):
        if self.allow_close:
            event.accept()
            return
        event.ignore()
        if not self.closing:
            if not self.face_editor.confirm_discard():
                return
            self.closing = True
            self.connection_monitor.stop()
            self.sync_controls()
            self.set_badge('Closing…')
            asyncio.create_task(self.shutdown())

    async def shutdown(self):
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)
        if self.session is not None:
            await self.disconnect()
        self.allow_close = True
        self.close()
        self.closed.set()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='HK11 PRO-A desktop controller')
    parser.add_argument('--address', default='', help='prefill the watch BLE address')
    parser.add_argument('--demo', action='store_true', help='use a simulated watch without Bluetooth')
    args = parser.parse_args(argv)
    factory = Hk11Session
    if args.demo:
        from hk11_fake_transport import FakeHk11Session

        factory = FakeHk11Session
        args.address = args.address or '00:11:22:33:44:55'

    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    with loop:
        window = Hk11Window(factory, args.address, demo=args.demo)
        window.show()
        loop.run_until_complete(window.closed.wait())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
