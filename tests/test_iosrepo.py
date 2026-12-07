"""tools/iosrepo: the iOS repository's pins, their moves, and the index jailbreak package managers read."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import bz2
import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader('iosrepo', str(ROOT / 'tools/iosrepo'))
iosrepo = module_from_spec(spec_from_loader('iosrepo', loader))
loader.exec_module(iosrepo)


def deb(control):
    """A .deb as resize-apfs's scripts/jailbreak_package.py writes it."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w:gz') as tar:
        data = control.encode()
        info = tarfile.TarInfo('./control')
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    out = bytearray(b'!<arch>\n')
    for name, body in (('debian-binary', b'2.0\n'), ('control.tar.gz', raw.getvalue()), ('data.tar.gz', gzip.compress(b''))):
        out += f'{name:<16}{0:<12}{0:<6}{0:<6}{"100644":<8}{len(body):<10}`\n'.encode() + body
        if len(body) % 2:
            out += b'\n'
    return bytes(out)


PIN = {'repository': 'OrchardLinux/resize-apfs', 'track': 'releases', 'asset': 'resize-apfs_{version}_{arch}.deb',
       'architectures': ['iphoneos-arm', 'iphoneos-arm64']}


class IOSRepoTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.packages = Path(self.folder.name)
        patch = mock.patch.object(iosrepo, 'PACKAGES', self.packages)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.folder.cleanup)

    def write(self, name, source):
        path = self.packages / name / 'ios' / 'package.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(source))

    def output(self, run, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run(*args)
        return out.getvalue()

    def release(self, tag, assets):
        files = {f'https://example.com/{name}': data for name, data in assets.items()}
        def fetch(url, binary=True):
            if url.startswith('https://api.github.com/'):
                return json.dumps({'tag_name': tag, 'assets': [{'name': name, 'browser_download_url': f'https://example.com/{name}'}
                                                               for name in assets]})
            return files[url]
        return fetch

    def test_a_package_waits_for_its_first_release_with_packages(self):
        self.write('resize-apfs', PIN)
        iosrepo.check()
        self.assertEqual(self.output(iosrepo.wanted), '')

    def test_follow_pins_every_architecture_with_its_checksum(self):
        self.write('resize-apfs', PIN)
        arm, arm64 = b'rootful', b'rootless'
        moved = iosrepo.follow_one('resize-apfs', fetch=self.release('v0.6.0', {
            'resize-apfs_0.6.0_iphoneos-arm.deb': arm, 'resize-apfs_0.6.0_iphoneos-arm64.deb': arm64,
            'ResizeAPFS-0.6.0.zip': b'zip'}))
        self.assertTrue(moved)
        source = iosrepo.pin('resize-apfs')
        self.assertEqual((source['tag'], source['version']), ('v0.6.0', '0.6.0'))
        self.assertEqual(source['files']['iphoneos-arm']['sha256'], hashlib.sha256(arm).hexdigest())
        iosrepo.check()
        lines = self.output(iosrepo.wanted).splitlines()
        self.assertEqual(lines[1].split(), ['iphoneos-arm64', 'resize-apfs_0.6.0_iphoneos-arm64.deb',
                                            'https://example.com/resize-apfs_0.6.0_iphoneos-arm64.deb', hashlib.sha256(arm64).hexdigest()])

    def test_a_release_without_every_package_moves_nothing(self):
        self.write('resize-apfs', PIN)
        self.assertFalse(iosrepo.follow_one('resize-apfs', fetch=self.release('v0.5.2', {'ResizeAPFS-0.5.2.zip': b'zip'})))
        self.assertNotIn('tag', iosrepo.pin('resize-apfs'))

    def test_never_back_to_an_older_release(self):
        self.write('resize-apfs', dict(PIN, tag='v0.6.0', version='0.6.0', files={}))
        self.assertFalse(iosrepo.follow_one('resize-apfs', fetch=self.release('v0.5.9', {
            'resize-apfs_0.5.9_iphoneos-arm.deb': b'a', 'resize-apfs_0.5.9_iphoneos-arm64.deb': b'b'})))
        self.assertTrue(iosrepo.follow_one('resize-apfs', fetch=self.release('v0.10.0', {
            'resize-apfs_0.10.0_iphoneos-arm.deb': b'a', 'resize-apfs_0.10.0_iphoneos-arm64.deb': b'b'})))

    def test_check_refuses_a_pin_without_a_checksum(self):
        self.write('resize-apfs', dict(PIN, tag='v0.6.0', version='0.6.0',
                                       files={'iphoneos-arm': {'url': 'https://x/resize-apfs_0.6.0_iphoneos-arm.deb'}}))
        with self.assertRaises(SystemExit):
            iosrepo.check()

    def test_index_lists_each_package_with_its_file_and_checksums(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            data = deb('Package: org.orchardlinux.resize-apfs\nName: Resize APFS\nVersion: 0.6.0\nArchitecture: iphoneos-arm64\n')
            (folder / 'resize-apfs_0.6.0_iphoneos-arm64.deb').write_bytes(data)
            iosrepo.index(SimpleNamespace(dir=temporary))
            packages = (folder / 'Packages').read_text()
            self.assertIn('Package: org.orchardlinux.resize-apfs\n', packages)
            self.assertIn('Filename: ./resize-apfs_0.6.0_iphoneos-arm64.deb\n', packages)
            self.assertIn(f'Size: {len(data)}\n', packages)
            self.assertIn(f'SHA256: {hashlib.sha256(data).hexdigest()}\n', packages)
            self.assertEqual(gzip.decompress((folder / 'Packages.gz').read_bytes()).decode(), packages)
            self.assertEqual(bz2.decompress((folder / 'Packages.bz2').read_bytes()).decode(), packages)
            release = (folder / 'Release').read_text()
            self.assertIn('Architectures: iphoneos-arm iphoneos-arm64\n', release)
            self.assertIn(f' {hashlib.sha256(packages.encode()).hexdigest()} {len(packages)} Packages\n', release)

    def test_prune_names_only_packages_no_pin_keeps(self):
        out = self.output(iosrepo.prune, SimpleNamespace(keep=['a_1_iphoneos-arm.deb'],
                                                         assets=['a_1_iphoneos-arm.deb', 'a_0_iphoneos-arm.deb', 'Packages', 'Release']))
        self.assertEqual(out.split(), ['a_0_iphoneos-arm.deb'])

    def test_current_only_when_the_index_lists_exactly_the_pins(self):
        arm, arm64 = hashlib.sha256(b'rootful').hexdigest(), hashlib.sha256(b'rootless').hexdigest()
        self.write('resize-apfs', dict(PIN, tag='v0.6.0', version='0.6.0',
                                       files={'iphoneos-arm': {'url': 'https://x/a', 'sha256': arm},
                                              'iphoneos-arm64': {'url': 'https://x/b', 'sha256': arm64}}))
        stanzas = [f'Package: p\nFilename: ./resize-apfs_0.6.0_iphoneos-arm.deb\nSize: 7\nSHA256: {arm}\n',
                   f'Package: p\nFilename: ./resize-apfs_0.6.0_iphoneos-arm64.deb\nSize: 8\nSHA256: {arm64}\n']

        def current(*extra):
            with tempfile.TemporaryDirectory() as temporary:
                packages = Path(temporary) / 'Packages'
                packages.write_text('\n'.join(stanzas + list(extra)))
                with self.assertRaises(SystemExit) as done:
                    iosrepo.current(SimpleNamespace(packages=packages))
                return done.exception.code == 0

        self.assertTrue(current())
        # A package no pin names any more, or another checksum: publish again.
        self.assertFalse(current('Package: q\nFilename: ./old.deb\nSHA256: 00\n'))
        stanzas[1] = stanzas[1].replace(arm64, arm)
        self.assertFalse(current())

if __name__ == '__main__':
    unittest.main()
