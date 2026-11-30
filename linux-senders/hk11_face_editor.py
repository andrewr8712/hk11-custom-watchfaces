"""Qt editor for offline watch-face templates and WF files."""
from pathlib import Path
from struct import error as StructError, unpack_from

from PIL import Image
from PySide6.QtCore import Qt, QTime, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from hk11_face_studio import FaceDocument, PreviewSample
from packetize import build_transfer

FACE_ERRORS = (OSError, ValueError, StructError, IndexError, Image.DecompressionBombError)
TEMPLATES = {
    'digits-control': 'Hour digit spacing · control',
    'digits-spacing': 'Hour digit spacing · wider',
    'analog-control': 'Analog hands · tiled control',
    'analog-pivot': 'Analog hands · pivot experiment',
    'battery-level': 'Battery gauge and percent',
    'motion-param10': 'Animation · parameter 10',
    'motion-param12': 'Animation · parameter 12',
    'weather-fields': 'Weather icon, number and unit',
    'alarm-tap-control': 'Stopwatch shortcut · control',
    'alarm-tap-variant': 'Stopwatch shortcut · active',
    'stopwatch-tap-boundaries': 'Stopwatch shortcut · boundary experiment',
}
COLLECTION = {
    'graphite-field': 'Graphite Field · analog',
    'silver-studio': 'Silver Studio · analog',
    'deep-current': 'Deep Current · analog',
    'pocket-lcd': 'Pocket LCD · digital',
    'tideline': 'Tideline · digital',
    'dune-hour': 'Dune Hour · digital',
    'open-quarter': 'Open Quarter · analog',
}
IMPORTED_PACK = {
    'casio_f91w_classic': 'Casio F-91W Classic',
    'gshock_square_stealth': 'G-Shock Square Stealth',
    'submariner_diver_digital': 'Submariner Diver Digital',
    'monaco_racing_blue': 'Monaco Racing Blue',
    'nautilus_slate_ribbed': 'Nautilus Slate Ribbed',
    'santos_roman_dress': 'Santos Roman Dress',
    'bauhaus_minimal': 'Bauhaus Minimal',
    'carbon_tachymeter': 'Carbon Tachymeter',
    'cyber_tactical_hud': 'Cyber Tactical HUD',
    'aurora_glass_gradient': 'Aurora Glass Gradient',
    'pip_terminal_crt': 'Pip Terminal CRT',
    'nordic_topo_field': 'Nordic Topo Field',
}
IMPORTED_ART_PACK = {
    'black_iron_mechanical': 'Black Iron Mechanical',
    'crimson_turbine_mech': 'Crimson Turbine Mech',
    'cyber_circuit_matrix': 'Cyber Circuit Matrix',
    'emerald_turbofan_field': 'Emerald Turbofan Field',
    'obsidian_gold_tourbillon': 'Obsidian Gold Tourbillon',
    'pearlescent_ivory_luxury': 'Pearlescent Ivory Luxury',
    'silver_mecha_chronograph': 'Silver Mecha Chronograph',
    'sapphire_prism_tech': 'Sapphire Prism Tech',
    'obsidian_ash_business': 'Obsidian Ash Business',
    'golden_mountain_horizon': 'Golden Mountain Horizon',
    'cobalt_streamlight_glass': 'Cobalt Streamlight Glass',
    'cosmic_black_hole': 'Cosmic Black Hole',
}


class FaceEditor(QWidget):
    def __init__(self, root, image_preview):
        super().__init__()
        self.root = root
        self.image_preview = image_preview
        self.document = None
        self.source = None
        self.dirty = False
        self.active_template_index = -1
        layout = QVBoxLayout(self)
        intro = QLabel('Open or customize a face. The preview uses sample values and approximate positions.')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.templates = QComboBox()
        self.templates.setAccessibleName('Watch-face template')
        self.templates.setPlaceholderText('Choose a template')
        self.templates.addItem('Ember digital', root / 'examples' / 'ember.bin')
        for name, title in COLLECTION.items():
            self.templates.addItem(title, root / 'examples' / 'watchfaces' / 'collection' / f'{name}.bin')
        for folder, group_label, pack in (
            ('imported-pack', 'imported digital', IMPORTED_PACK),
            ('imported-art-pack', 'art pack', IMPORTED_ART_PACK),
        ):
            self.templates.insertSeparator(self.templates.count())
            for name, title in pack.items():
                path = root / 'examples' / 'watchfaces' / folder / name / f'{name}.bin'
                self.templates.addItem(f'{title} · {group_label}', path)
        self.templates.insertSeparator(self.templates.count())
        for name, title in TEMPLATES.items():
            self.templates.addItem(title, root / 'examples' / 'watchfaces' / f'{name}.bin')
        toolbar.addWidget(self.templates, 1)
        self.templates.activated.connect(self.select_template)
        self.button(toolbar, 'Open WF…', self.open_dialog)
        exports = QHBoxLayout()
        layout.addLayout(exports)
        self.button(exports, 'Save face…', self.save_face)
        self.button(exports, 'Export Android transfer.dat…', self.save_transfer)
        exports.addStretch()

        body = QHBoxLayout()
        layout.addLayout(body)
        left = QVBoxLayout()
        body.addLayout(left, 1)
        self.preview = QLabel()
        left.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        sample = QFormLayout()
        self.sample_form = sample
        left.addLayout(sample)
        self.time = QTimeEdit()
        self.time.setDisplayFormat('HH:mm:ss')
        self.time.setTime(QTime(10, 8, 20))
        self.time.timeChanged.connect(self.refresh_preview)
        sample.addRow('Sample time', self.time)
        self.battery = self.spin(sample, 'Battery percentage', 0, 100, 70)
        self.battery_frame = self.spin(sample, 'Battery frame', 0, 10, 7)
        self.temperature = self.spin(sample, 'Temperature', 0, 99, 18)
        self.weather_icon = self.spin(sample, 'Weather icon frame', 0, 8, 1)
        self.animation_frame = self.spin(sample, 'Animation frame', 0, 999, 0)
        self.animation_timer = QTimer(self)
        self.animation_timer.timeout.connect(self.advance_animation)
        self.play = QPushButton('Play sample animation', checkable=True)
        self.play.toggled.connect(self.toggle_animation)
        sample.addRow(self.play)
        self.fahrenheit = QCheckBox('Use Fahrenheit glyph')
        self.fahrenheit.toggled.connect(self.refresh_preview)
        sample.addRow(self.fahrenheit)

        right = QVBoxLayout()
        body.addLayout(right, 1)
        self.components = QComboBox()
        self.components.setAccessibleName('Component')
        self.components.currentIndexChanged.connect(self.show_component)
        right.addWidget(self.components)
        self.metadata = QLabel()
        self.metadata.setWordWrap(True)
        right.addWidget(self.metadata)
        self.asset_preview = QLabel()
        right.addWidget(self.asset_preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        fields = QFormLayout()
        right.addLayout(fields)
        self.x = QSpinBox()
        self.y = QSpinBox()
        for field, name in ((self.x, 'X'), (self.y, 'Y')):
            field.setRange(0, 65535)
            fields.addRow(name, field)
        self.first = QLineEdit()
        self.second = QLineEdit()
        fields.addRow('Parameter 1', self.first)
        fields.addRow('Parameter 2', self.second)
        self.parameter_hint = QLabel()
        self.parameter_hint.setWordWrap(True)
        right.addWidget(self.parameter_hint)
        self.button(right, 'Apply component values', self.apply_component)
        assets = QHBoxLayout()
        right.addLayout(assets)
        self.button(assets, 'Replace PNG…', self.replace_art)
        self.button(assets, 'Save PNG…', self.save_art)
        self.button(right, 'Add overlays from template…', self.add_overlays)
        self.button(right, 'Remove component', self.remove_component)
        right.addStretch()

        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.open_face(self.templates.itemData(0))

    @staticmethod
    def button(layout, text, callback):
        widget = QPushButton(text)
        widget.clicked.connect(callback)
        layout.addWidget(widget)

    def spin(self, layout, name, minimum, maximum, default):
        widget = QSpinBox()
        widget.setRange(minimum, maximum)
        widget.setValue(default)
        widget.valueChanged.connect(self.refresh_preview)
        layout.addRow(name, widget)
        return widget

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open watch face', '', 'Watch faces (*.bin *.wf);;All files (*)')
        if path:
            self.open_face(Path(path))

    def select_template(self, index):
        template = self.templates.itemData(index)
        if template is not None:
            self.open_face(template)
        self.templates.setCurrentIndex(self.active_template_index)

    def open_face(self, path):
        if not self.confirm_discard():
            return
        try:
            document = FaceDocument(path)
        except FACE_ERRORS as error:
            self.status.setText(f'Could not open face. {error}')
            return
        self.document, self.source = document, path
        self.active_template_index = self.templates.findData(path)
        self.templates.setCurrentIndex(self.active_template_index)
        self.dirty = False
        self.play.setChecked(False)
        self.populate_components()
        self.status.setText(f'Opened {path.name}.')
        self.refresh_preview()

    def confirm_discard(self):
        return not self.dirty or QMessageBox.question(
            self, 'Discard edits?', 'Discard unsaved watch-face edits?'
        ) == QMessageBox.StandardButton.Yes

    def populate_components(self, selected=0):
        self.components.blockSignals(True)
        self.components.clear()
        for number, component in enumerate(self.document.components, 1):
            self.components.addItem(f'{number}. {component.name}')
        self.components.setCurrentIndex(min(selected, self.components.count() - 1))
        self.components.blockSignals(False)
        self.show_component()
        keys = {(c.kind, c.binding) for c in self.document.components}
        has_animation = self.animation_component() is not None
        for field, visible in (
            (self.time, any(binding in (5, 6, 7) and kind in (1, 4) for kind, binding in keys)),
            (self.battery, (4, 82) in keys),
            (self.battery_frame, (2, 29) in keys),
            (self.temperature, (8, 105) in keys),
            (self.weather_icon, (8, 105) in keys),
            (self.fahrenheit, (8, 105) in keys),
            (self.animation_frame, has_animation),
            (self.play, has_animation),
        ):
            self.sample_form.setRowVisible(field, visible)
        if not has_animation:
            self.play.setChecked(False)

    def animation_component(self):
        return next((c for c in self.document.components
                     if (c.kind, c.binding) == (2, 102) and c.frames), None)

    def toggle_animation(self, enabled):
        if enabled and (component := self.animation_component()) is not None:
            interval = {10: 110, 12: 130}.get(component.first >> 16, 125)
            self.animation_timer.start(interval)
            self.play.setText('Pause sample animation')
        else:
            self.animation_timer.stop()
            self.play.setText('Play sample animation')

    def advance_animation(self):
        component = self.animation_component()
        if component is None:
            self.play.setChecked(False)
        else:
            self.animation_frame.setValue((self.animation_frame.value() + 1) % min(component.frames, 1000))

    def hideEvent(self, event):
        self.play.setChecked(False)
        super().hideEvent(event)

    def add_overlays(self):
        choices = {
            self.templates.itemText(index): self.templates.itemData(index)
            for index in range(self.templates.count()) if self.templates.itemData(index) is not None
        }
        title, accepted = QInputDialog.getItem(
            self, 'Add template overlays', 'Source template', list(choices), editable=False,
        )
        if not accepted:
            return
        start = len(self.document.components)
        try:
            count = self.document.add_overlays(FaceDocument(choices[title]))
        except FACE_ERRORS as error:
            self.status.setText(f'Could not add template overlays. {error}')
            return
        if count:
            self.dirty = True
            self.populate_components(start)
            self.refresh_preview()
        self.status.setText(f'Added {count} overlay component(s).')

    def remove_component(self):
        index = self.components.currentIndex()
        try:
            self.document.remove_component(index)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.dirty = True
        self.populate_components(index)
        self.refresh_preview()
        self.status.setText('Component removed.')

    def component(self):
        return self.document.components[self.components.currentIndex()]

    def show_component(self, *_args):
        if self.document is None or self.components.currentIndex() < 0:
            return
        c = self.component()
        self.x.setValue(c.x)
        self.y.setValue(c.y)
        self.first.setText(f'0x{c.first:08x}')
        self.second.setText(f'0x{c.second:08x}')
        hint = {
            1: 'Candidate pivot X/Y are the low/high halves of parameter 1.',
            4: 'The second byte of parameter 1 affects digit spacing.',
            5: 'Candidate width/height are the low/high halves of parameter 1. Stopwatch uses action 0x0c.',
        }.get(c.kind, '')
        if (c.kind, c.binding) == (2, 102):
            hint = 'The high half of parameter 1 affects playback speed.'
        elif (c.kind, c.binding) == (8, 105):
            hint = 'Parameter 2’s high byte selects the weather field.'
        self.parameter_hint.setText(hint)
        self.asset_preview.clear()
        details = f'Kind {c.kind} · binding {c.binding} · {c.frames} frames'
        try:
            image = self.document.image(c.asset)
            codec, = unpack_from('<H', self.document.assets[c.asset], 8)
            self.asset_preview.setPixmap(self.image_preview(image, 128, 120))
            shared = sum(entry.asset == c.asset for entry in self.document.components)
            details += f'\n{image.width} × {image.height} · PA 0x{codec:04x} · used by {shared} record(s)'
        except FACE_ERRORS:
            details += '\nThis asset could not be previewed. Its bytes are preserved.'
        self.metadata.setText(details)

    def refresh_preview(self, *_args):
        if self.document is None:
            return
        time = self.time.time()
        sample = PreviewSample(time.hour(), time.minute(), time.second(), self.battery.value(),
                               self.battery_frame.value(), self.temperature.value(),
                               self.weather_icon.value(), self.fahrenheit.isChecked(),
                               self.animation_frame.value())
        try:
            image = self.document.preview(sample)
        except FACE_ERRORS:
            self.preview.clear()
            self.preview.setText('Preview unavailable for this face.')
        else:
            self.preview.setPixmap(self.image_preview(image, 224, 270))

    def apply_component(self):
        try:
            first, second = (int(field.text().strip(), 0) for field in (self.first, self.second))
            if not all(0 <= value <= 0xffffffff for value in (first, second)):
                raise ValueError
        except ValueError:
            self.status.setText('Enter decimal or 0x-prefixed values from 0 to 0xffffffff.')
            return
        index = self.components.currentIndex()
        self.document.edit_component(index, self.x.value(), self.y.value(), first, second)
        self.components.setItemText(index, f'{index + 1}. {self.component().name}')
        self.dirty = True
        self.status.setText('Component values updated.')
        if self.play.isChecked():
            self.toggle_animation(True)
        self.refresh_preview()

    def replace_art(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Replace component artwork', '', 'PNG images (*.png)')
        if path:
            try:
                with Image.open(path) as image:
                    self.document.replace_artwork(self.component().asset, image)
            except FACE_ERRORS as error:
                self.status.setText(f'Could not replace artwork. {error}')
                return
            self.dirty = True
            self.status.setText('Artwork replaced for every component that shares this asset.')
            self.show_component()
            self.refresh_preview()

    def save_art(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save component artwork', 'asset.png', 'PNG images (*.png)')
        if path:
            try:
                self.document.image(self.component().asset).save(path, 'PNG')
            except FACE_ERRORS as error:
                self.status.setText(f'Could not save artwork. {error}')
            else:
                self.status.setText(f'Saved {Path(path).name}.')

    def save_face(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save watch face', 'custom-face.bin', 'Watch faces (*.bin)')
        if path:
            try:
                Path(path).write_bytes(self.document.data())
            except FACE_ERRORS as error:
                self.status.setText(f'Could not save face. {error}')
            else:
                self.source = Path(path)
                self.dirty = False
                self.status.setText(f'Saved {self.source.name}.')

    def save_transfer(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export Android installer resource', 'transfer.dat', 'Android transfer (*.dat)')
        if path:
            try:
                Path(path).write_bytes(build_transfer(self.source.name, self.document.data()))
            except FACE_ERRORS as error:
                self.status.setText(f'Could not export transfer. {error}')
            else:
                self.status.setText('Exported Android installer resource. Place it in build/assets/transfer.dat.')
