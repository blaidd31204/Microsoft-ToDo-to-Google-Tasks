import unittest
from unittest.mock import patch
import getpass
import warnings
import graph_inventory as g

class Tests(unittest.TestCase):
    def test_opaque_token(self):
        fake = 'abcDEF0123456789._~+-/='
        self.assertEqual(g.normalize_token(fake), fake)
        self.assertEqual(g.normalize_token('Bearer ' + fake), fake)
    def test_bad_token(self):
        for value in ['', 'short', 'x'*20+'\r\nInjected: value', 'x'*20+' y']:
            with self.assertRaises(ValueError):
                g.normalize_token(value)
    def test_hidden_prompt(self):
        with patch.object(g.sys.stdin, 'isatty', return_value=True), patch.object(g.getpass, 'getpass', return_value='a'*30):
            self.assertEqual(g.read_token(), 'a'*30)
    def test_no_visible_fallback(self):
        def fallback(*args):
            warnings.warn('cannot hide', getpass.GetPassWarning)
            self.fail('visible fallback reached')
        with patch.object(g.sys.stdin, 'isatty', return_value=True), patch.object(g.getpass, 'getpass', side_effect=fallback):
            with self.assertRaises(getpass.GetPassWarning): g.read_token()
    def test_redirected_input(self):
        with patch.object(g.sys.stdin, 'isatty', return_value=False):
            with self.assertRaises(ValueError): g.read_token()

if __name__ == '__main__': unittest.main()
