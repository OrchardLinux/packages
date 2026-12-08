"""The Quickshell recipe's patches, read as they are (no build).

0002 adds WlrLayershell.keepAlive. A panel that does not set it must behave
exactly as before (deleted when hidden), and QS_LAYERSHELL_KEEP_ALIVE=0 must
restore that for every panel.
"""
from pathlib import Path
import re
import unittest

QUICKSHELL = Path(__file__).resolve().parents[1] / 'packages/quickshell'


class QuickshellPatches(unittest.TestCase):
    def test_the_recipe_applies_every_patch_in_order(self):
        recipe = (QUICKSHELL / 'arch/PKGBUILD').read_text()
        listed = re.search(r'_patches=\(\n(.*?)\n\)', recipe, re.S).group(1).split()
        self.assertEqual(listed, sorted(p.name for p in (QUICKSHELL / 'patches').glob('*.patch')))
        self.assertIn('patch -Np1 --fuzz=0 -i "${srcdir}/${patch}"', recipe)

    def test_keep_alive_is_opt_in_and_has_a_process_wide_off_switch(self):
        patch = (QUICKSHELL / 'patches/0002-layershell-keep-alive.patch').read_text()
        self.assertIn('+	Q_OBJECT_BINDABLE_PROPERTY_WITH_ARGS(WlrLayershell, bool, bKeepAlive, false, '
                      '&WlrLayershell::keepAliveChanged);', patch)
        self.assertIn('+	Q_PROPERTY(bool keepAlive READ keepAlive WRITE setKeepAlive NOTIFY keepAliveChanged);', patch)
        self.assertIn('-	return true;', patch)
        self.assertIn('+	static const bool forceDelete = qEnvironmentVariable("QS_LAYERSHELL_KEEP_ALIVE") '
                      '== QStringLiteral("0");', patch)
        self.assertIn('+	return !this->bKeepAlive.value() || forceDelete;', patch)

    def test_a_reused_window_gets_current_state_and_hidden_ones_commit_nothing(self):
        patch = (QUICKSHELL / 'patches/0002-layershell-keep-alive.patch').read_text()
        self.assertIn('+				if (!this->window->isVisible()) this->prepareReuseWindow();', patch)
        self.assertIn('+		this->bridge->state = this->computeState();', patch)
        self.assertIn('+		if (this->isVisibleDirect()) this->bridge->commitState();', patch)
        # Turning keep-alive off while hidden releases the kept window at once.
        self.assertIn('+	if (!this->bKeepAlive && !this->mVisible && !this->isVisibleDirect()) this->deleteWindow();',
                      patch)


if __name__ == '__main__':
    unittest.main()
