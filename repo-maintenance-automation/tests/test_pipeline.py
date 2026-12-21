#!/usr/bin/env python3
"""Offline regression rig for the harvester pipeline. No network, no GitHub.

Run:  python3 tests/test_pipeline.py
Exit: 0 = all green, 1 = failures.
"""

import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

def _find_module_dir():
    """Locate the dir containing formatter.py, whichever layout we run in.

    Layouts supported:
      - cell:    lumohub/tests/test_pipeline.py + lumohub/rma/*.py
      - repo:    repo-maintenance-automation/tests/ + repo-maintenance-automation/*.py
    """
    here = Path(__file__).resolve().parent
    for cand in (here / "rma", here.parent / "rma", here.parent):
        if (cand / "formatter.py").exists():
            return cand
    raise RuntimeError("formatter.py not found near test rig")

SRC = _find_module_dir()
sys.path.insert(0, str(SRC))

def _find_fixtures_dir():
    here = Path(__file__).resolve().parent
    for cand in (here.parent / "fixtures", here.parent.parent, here.parent):
        if (cand / "MODELS.md").exists():
            return cand
    return here.parent  # fixtures optional for some runs

FIXTURES = _find_fixtures_dir()

import formatter  # noqa: E402
import classifier  # noqa: E402


PIPE_DESC = "A | B | C pipe separator test"
CTRL_DESC = "line1\nline2\ttabbed\x00null"


def structural_pipes(row: str) -> int:
    """Count unescaped (structural) pipes in a table row."""
    masked = re.sub(r"\\\|", "X", row)
    return masked.count("|")


class TestSanitizeCell(unittest.TestCase):
    def test_pipe_escaped(self):
        self.assertEqual(formatter.sanitize_cell(PIPE_DESC),
                         "A \\| B \\| C pipe separator test")

    def test_already_escaped_not_double_escaped(self):
        self.assertEqual(formatter.sanitize_cell("A \\| B"), "A \\| B")

    def test_control_chars_stripped(self):
        out = formatter.sanitize_cell(CTRL_DESC)
        self.assertNotIn("\n", out)
        self.assertNotIn("\x00", out)
        self.assertNotIn("\t", out)

    def test_none_and_empty(self):
        self.assertEqual(formatter.sanitize_cell(None), "")
        self.assertEqual(formatter.sanitize_cell(""), "")

    def test_whitespace_collapsed(self):
        self.assertEqual(formatter.sanitize_cell("  lots   of \t space  "),
                         "lots of space")


class TestRowBuilders(unittest.TestCase):
    def _ds_row(self, desc):
        return formatter.format_dataset_row({
            "name": "test-ds", "url": "https://github.com/o/test-ds",
            "description": desc, "stars": 5, "language": "Python",
        })

    def test_dataset_row_column_count(self):
        # 6 columns (DATASETS.md schema) => 7 structural pipes
        self.assertEqual(structural_pipes(self._ds_row("plain")), 7)

    def test_dataset_row_pipes_in_description_survive(self):
        row = self._ds_row(PIPE_DESC)
        self.assertEqual(structural_pipes(row), 7)
        self.assertIn("A \\| B \\| C", row)

    def test_paper_row_venue_code_dataset_columns(self):
        row = formatter.format_paper_row({
            "name": "p", "url": "https://github.com/o/p",
            "description": "d",
        })
        # 6-col papers schema: title | authors | venue | code | dataset | desc
        self.assertIn("| [p](https://github.com/o/p) | — | — | https://github.com/o/p | — | d |", row)

    def test_untrusted_description_control_chars(self):
        row = formatter.format_tool_row({
            "name": "x", "url": "https://github.com/o/x",
            "description": CTRL_DESC, "stars": 2, "language": "Rust",
        })
        self.assertNotIn("\x00", row)
        self.assertNotIn("\n", row)


class TestYearSectionResolver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _write_fixture(self, name, divs):
        p = Path(self.tmp) / name
        p.write_text("\n".join(
            f'### <div id="{d}">{d.split("-")[1]}</div>\n' for d in divs
        ))
        return p

    def test_prefers_current_year(self):
        p = self._write_fixture("M.md", ["models-2024", "models-2026"])
        anchor = formatter._target_year_section(str(p), "models")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"models-2026"'), anchor)

    def test_falls_back_to_highest_year(self):
        # Simulated year 2027: 2027 div absent -> 2026 must win
        p = self._write_fixture("M.md", ["models-2024", "models-2026"])

        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2027, 6, 1)

        with patch.object(formatter, "datetime", FakeDT):
            anchor = formatter._target_year_section(str(p), "models")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"models-2026"'), anchor)

    def test_new_year_wins_when_present(self):
        # 2027 div exists in file and it is 2027 -> 2027 wins
        p = self._write_fixture("M.md", ["models-2025", "models-2027"])

        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2027, 6, 1)

        with patch.object(formatter, "datetime", FakeDT):
            anchor = formatter._target_year_section(str(p), "models")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"models-2027"'), anchor)

    def test_no_year_divs_returns_none(self):
        p = Path(self.tmp) / "empty.md"
        p.write_text("nothing here\n")
        self.assertIsNone(formatter._target_year_section(str(p), "models"))

    def test_missing_file_returns_none(self):
        self.assertIsNone(
            formatter._target_year_section(str(Path(self.tmp) / "nope.md"), "models")
        )

    def test_real_fixture_modes_md_resolves(self):
        anchor = formatter._target_year_section(str(FIXTURES / "MODELS.md"), "models")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"models-2026"'), anchor)

    def test_real_fixture_tools_md_resolves(self):
        anchor = formatter._target_year_section(str(FIXTURES / "TOOLS.md"), "tools")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"tools-2026"'), anchor)

    def test_real_fixture_papers_md_resolves(self):
        anchor = formatter._target_year_section(str(FIXTURES / "PAPERS.md"), "papers")
        self.assertIsNotNone(anchor)
        self.assertIn(re.escape('"papers-2026"'), anchor)


class TestInsertionAgainstRealFixture(unittest.TestCase):
    """Full end-to-end insertion on a copy of the live MODELS.md."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.models = Path(self.tmp) / "MODELS.md"
        shutil.copy(FIXTURES / "MODELS.md", self.models)

    def _anchor(self):
        return formatter._target_year_section(str(self.models), "models")

    def test_pipey_row_inserts_cleanly(self):
        rows = [
            formatter.format_model_row({
                "name": "pipe-hero",
                "url": "https://github.com/someone/pipe-hero",
                "description": PIPE_DESC,
                "stars": 42, "language": "Python",
            })
        ]
        self.assertTrue(formatter.insert_rows_into_file(str(self.models), self._anchor(), rows))
        content = self.models.read_text()
        self.assertIn("A \\| B \\| C", content)
        self.assertIn("[pipe-hero](https://github.com/someone/pipe-hero)", content)

    def test_inserted_row_has_same_structural_pipe_count_as_neighbors(self):
        rows = [
            formatter.format_model_row({
                "name": "pipe-hero",
                "url": "https://github.com/someone/pipe-hero",
                "description": PIPE_DESC,
                "stars": 42, "language": "Python",
            })
        ]
        self.assertTrue(formatter.insert_rows_into_file(str(self.models), self._anchor(), rows))
        lines = self.models.read_text().splitlines()
        inserted = [l for l in lines if "pipe-hero" in l][0]
        neighbors = [l for l in lines if l.strip().startswith("|")
                     and "pipe-hero" not in l and "---" not in l][:3]
        self.assertEqual(len(neighbors), 3)
        for nb in neighbors:
            self.assertEqual(structural_pipes(inserted), structural_pipes(nb))

    def test_dupes_skipped(self):
        # rf-detr already listed -> new row with same identifiers must be
        # skipped and the file must remain byte-identical.
        before = self.models.read_bytes()
        rows = [
            formatter.format_model_row({
                "name": "rf-detr",
                "url": "https://github.com/roboflow/rf-detr",
                "description": "Vision model", "stars": 100, "language": "Python",
            })
        ]
        self.assertTrue(formatter.insert_rows_into_file(str(self.models), self._anchor(), rows))
        self.assertEqual(self.models.read_bytes(), before)


class TestClassifierSmoke(unittest.TestCase):
    def test_classify_known_shape(self):
        cand = {
            "name": "foo-datasets",
            "full_name": "someone/foo-datasets",
            "description": "A collection of QA pairs benchmark corpus",
            "topics": [],
        }
        cat, score = classifier.classify_repo(cand)
        self.assertEqual(cat, "dataset")
        self.assertGreaterEqual(score, 0.75)

    def test_corporate_blocked(self):
        cand = {
            "name": "foo",
            "full_name": "openai/foo",
            "description": "A dataset of QA pairs benchmark corpus",
            "topics": [],
        }
        cat, _ = classifier.classify_repo(cand)
        self.assertEqual(cat, "corporate")

    def test_tool_bucket_relevance_gate_rejects_generic_software(self):
        # The TOOL bucket is not a junk drawer: a repo with no LLM/ML
        # signal must not be reported as a tool (harvest-22 evidence:
        # megalinter/linter, franken_node/JS runtime, dbx/DB client,
        # ehr-risk-framework/clinical stats).
        for name, desc in [
            ("megalinter", "MegaLinter analyzes 50 languages, 22 formats, 21 tooling formats, excessive copy-pastes, spelling mistakes and security issues in your repository sources with a GitHub Action, other CI tools or local"),
            ("franken_node", "Trust-native JavaScript/TypeScript runtime platform built on franken_engine with deterministic compatibility, migration autopilot, extension trust controls, and incident replay."),
            ("dbx", "A modern database client and SQL editor for developers."),
            ("ehr-risk-framework", "Clinical risk prediction framework for EHR data with logistic regression."),
        ]:
            cand = {"name": name, "full_name": f"someone/{name}", "description": desc, "topics": []}
            cat, _ = classifier.classify_repo(cand)
            self.assertNotEqual(cat, "tool", f"{name} should not be classified as tool")

    def test_tool_bucket_accepts_real_llm_tools(self):
        # Genuine LLM tooling must survive the gate and the tool threshold.
        for name, desc, topics in [
            ("sglang", "SGLang is a fast serving framework for large language models and vision language models.", ["llm", "inference"]),
            ("vllm", "A high-throughput and memory-efficient inference and serving engine for LLMs.", ["llm", "inference-server"]),
            ("lmdeploy", "LMDeploy is a toolkit for compressing, deploying, and serving LLMs.", ["llm", "inference"]),
            ("unsloth", "Finetune and train LLMs 30x faster with less memory.", ["llm", "fine-tuning"]),
            ("dspy", "DSPy: The framework for programming-not prompting-language models", ["llm", "framework"]),
            ("litellm", "Call 100+ LLM APIs in OpenAI format", ["llm", "openai"]),
            ("ratel", "The continuous improvement layer for AI agents. Ratel reads every run, finds what breaks, and comes to you with the fix.", []),
        ]:
            cand = {"name": name, "full_name": f"x/{name}", "description": desc, "topics": topics}
            cat, _ = classifier.classify_repo(cand)
            self.assertEqual(cat, "tool", f"{name} should be classified as tool")

    def test_tool_bucket_requires_relevance_not_just_keywords(self):
        # Generic software words alone (platform/framework/sdk/api/cli...)
        # are not enough without a relevance signal.
        cand = {
            "name": "some-platform",
            "full_name": "someone/some-platform",
            "description": "A platform framework toolkit library sdk api cli dashboard pipeline workflow orchestrator",
            "topics": [],
        }
        cat, _ = classifier.classify_repo(cand)
        self.assertNotEqual(cat, "tool")

    def test_generic_tool_keywords_deweighted(self):
        # A repo whose only tool evidence is generic words should not
        # out-score a repo with one task-specific keyword.
        generic = {
            "name": "a",
            "full_name": "x/a",
            "description": "platform framework toolkit library sdk api cli dashboard pipeline workflow orchestrator plugin extension harness studio lab server deployer compression",
            "topics": [],
        }
        specific = {
            "name": "b",
            "full_name": "x/b",
            "description": "LLM inference serving engine for large language models",
            "topics": [],
        }
        _, s_generic = classifier.classify_repo(generic)
        _, s_specific = classifier.classify_repo(specific)
        self.assertGreater(s_specific, s_generic)



class TestTableSchemaAlignment(unittest.TestCase):
    """Every row builder must emit exactly as many structural pipes as
    its target archive table's header row (columns + 1). Discovered in
    harvest-19: tool rows had an extra stars column (7 cols into a
    6-col table)."""

    def _header_cols(self, fixture, startswith):
        lines = (FIXTURES / fixture).read_text().splitlines()
        for i, l in enumerate(lines):
            if l.strip().startswith(startswith):
                # header line is the first | line after it
                for hl in lines[i + 1:]:
                    if hl.strip().startswith("|"):
                        return structural_pipes(hl) - 1  # cells
        raise AssertionError(f"header not found in {fixture}")

    def test_tool_row_matches_tools_table(self):
        cols = self._header_cols("TOOLS.md", "| Tool name |")
        row = formatter.format_tool_row({
            "name": "t", "url": "https://github.com/o/t",
            "description": "d", "stars": 1, "language": "Python",
        })
        self.assertEqual(structural_pipes(row) - 1, cols)

    def test_model_row_matches_models_table(self):
        cols = self._header_cols("MODELS.md", "| Model name |")
        row = formatter.format_model_row({
            "name": "m", "url": "https://github.com/o/m",
            "description": "d", "stars": 1, "language": "Python",
        })
        self.assertEqual(structural_pipes(row) - 1, cols)

    def test_dataset_row_matches_datasets_table(self):
        cols = self._header_cols("DATASETS.md", "| Dataset name |")
        row = formatter.format_dataset_row({
            "name": "d", "url": "https://github.com/o/d",
            "description": "desc", "stars": 1, "language": "Python",
        })
        self.assertEqual(structural_pipes(row) - 1, cols)

    def test_paper_row_matches_papers_table(self):
        cols = self._header_cols("PAPERS.md", "| Paper title |")
        row = formatter.format_paper_row({
            "name": "p", "url": "https://github.com/o/p",
            "description": "d",
        })
        self.assertEqual(structural_pipes(row) - 1, cols)

    def test_tool_row_has_no_star_marker(self):
        row = formatter.format_tool_row({
            "name": "t", "url": "https://github.com/o/t",
            "description": "d", "stars": 9999, "language": "Go",
        })
        self.assertNotIn("★", row)


class TestPendingRevisionsCount(unittest.TestCase):
    """Validator v1.2.0: the *(pending)* debt counter is informational."""

    def _load_va(self):
        import importlib.util
        from pathlib import Path
        here = Path(__file__).resolve().parent
        for cand in (here.parent / "validate-autonomy.py",
                     here.parent.parent / "validate-autonomy.py"):
            if cand.exists():
                spec = importlib.util.spec_from_file_location("va", cand)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        return None

    def test_pending_count_reports_debt(self):
        import tempfile
        va = self._load_va()
        if va is None:
            self.skipTest("validate-autonomy.py not found near test rig")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "REVISED-DESCRIPTIONS.md"
            p.write_text(
                "**A**\n*Original description:* x\n*Revised description:* *(pending)*\n\n"
                "**B**\n*Original description:* y\n*Revised description:* a real description\n\n"
            )
            pending, total = va.check_pending_revisions(p, {"validation": {"pending_marker": "*(pending)*"}})
            self.assertEqual(pending, 1)
            self.assertEqual(total, 2)

    def test_pending_count_zero_when_none(self):
        import tempfile
        va = self._load_va()
        if va is None:
            self.skipTest("validate-autonomy.py not found near test rig")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "REVISED-DESCRIPTIONS.md"
            p.write_text("**A**\n*Original description:* x\n*Revised description:* written\n")
            pending, total = va.check_pending_revisions(p, {"validation": {"pending_marker": "*(pending)*"}})
            self.assertEqual(pending, 0)
            self.assertEqual(total, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
