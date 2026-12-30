import tempfile
import unittest
from pathlib import Path

from testblast.graph import analyze


class JavaScriptGraphTests(unittest.TestCase):
    def make_repo(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return root

    def test_direct_and_transitive_imports_with_explanations(self):
        root = self.make_repo({
            "web/utils.ts": "export const value = 1;",
            "web/button.ts": "import { value } from './utils';",
            "web/feature.spec.ts": "import { value } from './button';",
            "web/direct.test.ts": "import './utils.ts';",
            "web/unrelated.spec.ts": "import React from 'react';",
        })
        result = analyze(root, ["web/utils.ts"])
        self.assertFalse(result.fallback)
        self.assertEqual(result.selected, ["web/direct.test.ts", "web/feature.spec.ts"])
        self.assertEqual(result.reasons["web/direct.test.ts"], ["imports web/utils.ts (changed)"])
        self.assertEqual(
            result.reasons["web/feature.spec.ts"],
            ["imports web/button.ts -> web/utils.ts (changed)"],
        )

    def test_index_reexports_and_commonjs(self):
        root = self.make_repo({
            "src/lib/index.ts": "export * from './date';",
            "src/lib/date.ts": "export const date = 1;",
            "src/adapter.cjs": "const lib = require('./lib');",
            "test/feature.test.js": "const adapter = require('../src/adapter.cjs');",
            "test/other.test.js": "require('node:assert');",
        })
        result = analyze(root, ["src/lib/date.ts"])
        self.assertFalse(result.fallback)
        self.assertEqual(result.selected, ["test/feature.test.js"])
        self.assertEqual(result.reasons["test/feature.test.js"], [
            "imports src/adapter.cjs -> src/lib/index.ts -> src/lib/date.ts (changed)"
        ])

    def test_comments_strings_and_bare_imports_do_not_make_edges(self):
        root = self.make_repo({
            "src/used.js": "export default 1;",
            "src/hidden.js": "export default 2;",
            "src/react.ts": "export default 3;",
            "src/consumer.test.mjs": """
                // import './hidden.js';
                /* require('./hidden.js'); */
                const text = "import './hidden.js'";
                const template = `require('./hidden.js')`;
                import React from 'react';
                import './used.js';
            """,
            "src/other.test.js": "test('unrelated', () => {});",
        })
        result = analyze(root, ["src/used.js"])
        self.assertFalse(result.fallback)
        self.assertEqual(result.selected, ["src/consumer.test.mjs"])
        for change in ("src/hidden.js", "src/react.ts"):
            result = analyze(root, [change], allow_unmapped=True)
            self.assertFalse(result.fallback)
            self.assertEqual(result.selected, [])
            self.assertEqual(result.unmapped, [change])

    def test_unmapped_and_deleted_preserve_fallback(self):
        root = self.make_repo({
            "src/orphan.ts": "export const x = 1;",
            "test/feature.test.ts": "import '../src/missing';",
            "test/other.test.ts": "import 'vitest';",
        })
        for change in ("src/orphan.ts", "src/missing.ts"):
            result = analyze(root, [change])
            self.assertTrue(result.fallback)
            self.assertEqual(result.unmapped, [change])
            self.assertEqual(result.selected, result.tests)
            allowed = analyze(root, [change], allow_unmapped=True)
            self.assertFalse(allowed.fallback)
            self.assertEqual(allowed.selected, [])

    def test_name_matching_is_preserved_and_unioned(self):
        root = self.make_repo({
            "src/widget.jsx": "export default function Widget() {}",
            "test/widget.test.jsx": "test('name match', () => {});",
            "test/integration.spec.tsx": "import Widget from '../src/widget';",
            "test/other.spec.js": "test('unrelated', () => {});",
        })
        result = analyze(root, ["src/widget.jsx"])
        self.assertFalse(result.fallback)
        self.assertEqual(result.selected, ["test/integration.spec.tsx", "test/widget.test.jsx"])
        self.assertEqual(result.reasons["test/widget.test.jsx"], ["name matches widget"])

    def test_multiline_named_import_and_literal_dynamic_import(self):
        root = self.make_repo({
            "src/data.ts": "export const value = 1;",
            "src/bridge.mjs": "export {\n value\n} from './data.ts';",
            "test/complex.test.tsx": "import {\n value\n} from '../src/bridge.mjs';",
            "test/dynamic.test.js": "const lazy = () => import('../src/data');",
        })
        result = analyze(root, ["src/data.ts"])
        self.assertFalse(result.fallback)
        self.assertEqual(result.selected, ["test/complex.test.tsx", "test/dynamic.test.js"])

    def test_dot_directory_imports_and_skipped_directories(self):
        root = self.make_repo({
            "src/index.ts": "export const x = 1;",
            "src/sub/index.ts": "export const y = 2;",
            "src/sub/flow.ts": "import '.'; import '..'; require('../node_modules/fake');",
            "src/node_modules/fake/index.js": "export default 1;",
            "test/flow.spec.ts": "import '../src/sub/flow';",
            "test/other.spec.ts": "import 'vitest';",
        })
        for changed in ("src/index.ts", "src/sub/index.ts"):
            result = analyze(root, [changed])
            self.assertFalse(result.fallback)
            self.assertEqual(result.selected, ["test/flow.spec.ts"])
        result = analyze(root, ["src/node_modules/fake/index.js"], allow_unmapped=True)
        self.assertEqual(result.unmapped, ["src/node_modules/fake/index.js"])
        self.assertEqual(result.selected, [])

    def test_cycles_and_ambiguous_extensionless_resolution(self):
        root = self.make_repo({
            "src/entry.js": "import './part';",
            "src/part.ts": "import './entry.js';",
            "src/part/index.ts": "export const x = 1;",
            "test/flow.test.js": "import '../src/entry.js';",
            "test/other.test.js": "test('unrelated', () => {});",
        })
        for change in ("src/part.ts", "src/part/index.ts"):
            result = analyze(root, [change])
            self.assertFalse(result.fallback)
            self.assertEqual(result.selected, ["test/flow.test.js"])


if __name__ == "__main__":
    unittest.main()
