"""
Copy detection for single-file source submissions. No database and no LLM:
the pipeline test that writes to the database is in test_source_files.py.
"""

import pytest

from app.config import get_settings
from app.database import engine
from app.grading import _build_user_prompt, _parse_grade_result
from app.pipeline import similarity_check_node
from app.similarity import SimilarityFlag, SubmissionText, find_similar_source_pairs
from app.source_tokenizer import tokenize_source

JAVA_STATS = """import java.util.Scanner;

// Reads numbers and prints simple statistics
public class Main {
    public static void main(String[] args) {
        Scanner sc = new Scanner(System.in);
        int count = sc.nextInt();
        int[] values = new int[count];
        int total = 0;
        for (int i = 0; i < count; i++) {
            values[i] = sc.nextInt();
            total += values[i];
        }
        int best = values[0];
        for (int v : values) {
            if (v > best) {
                best = v;
            }
        }
        System.out.println("Average: " + (double) total / count);
        System.out.println("Max: " + best);
    }
}
"""

JAVA_STATS_RENAMED = """import java.util.Scanner;

/* My own work.
   Computes the mean and the largest element. */
public class Main {
    public static void main(String[] args) {
        Scanner input = new Scanner(System.in);
        int n = input.nextInt();
        int[] data = new int[n];   // storage
        int sum = 0;
        for (int k = 0; k < n; k++) {
            data[k] = input.nextInt();
            sum += data[k];
        }
        int largest = data[0];
        for (int item : data) {
            if (item > largest) { largest = item; }
        }
        System.out.println("Mean = " + (double) sum / n);
        System.out.println("Largest = " + largest);
    }
}
"""

JAVA_STACK = """public class Stack {
    private Node head;

    private static class Node {
        final char symbol;
        final Node next;
        Node(char symbol, Node next) { this.symbol = symbol; this.next = next; }
    }

    public boolean balanced(String text) {
        for (char c : text.toCharArray()) {
            switch (c) {
                case '(', '[' -> head = new Node(c, head);
                case ')', ']' -> {
                    if (head == null) return false;
                    char open = head.symbol;
                    head = head.next;
                    if ((c == ')') != (open == '(')) return false;
                }
                default -> { }
            }
        }
        return head == null;
    }
}
"""

# The same scaffolding, with two different solutions inside it
TEMPLATE = """import java.util.Scanner;

public class Main {{
    public static void main(String[] args) {{
        Scanner sc = new Scanner(System.in);
        int n = sc.nextInt();
        System.out.println(solve(n));
    }}

    static long solve(int n) {{
{body}
    }}
}}
"""
BODY_PRIMES = """        boolean[] composite = new boolean[n + 1];
        long found = 0;
        for (int p = 2; p <= n; p++) {
            if (composite[p]) continue;
            found++;
            for (int m = p * p; m <= n && m > 0; m += p) composite[m] = true;
        }
        return found;"""
BODY_FIBONACCI = """        long previous = 0, current = 1;
        while (n-- > 0) {
            long following = previous + current;
            previous = current;
            current = following;
        }
        return previous > 1000000 ? previous % 1000000 : previous;"""

C_PROGRAM = """int largest(const int *a, int n) {
    int best = a[0];
    for (int i = 1; i < n; i++) {
        if (a[i] > best) best = a[i];
    }
    return best;
}
"""

PY_PROGRAM = """def bubble_sort(values):
    for i in range(len(values)):
        for j in range(len(values) - i - 1):
            if values[j] > values[j + 1]:
                values[j], values[j + 1] = values[j + 1], values[j]
    return values
"""


def pair(first: str, second: str, file_type: str, threshold: float = 0.85):
    subs = [
        SubmissionText(student_id=1, submission_id=11, code_cells=[(1, first)]),
        SubmissionText(student_id=2, submission_id=12, code_cells=[(1, second)]),
    ]
    return find_similar_source_pairs(subs, file_type, threshold)


def test_default_threshold():
    assert get_settings().SIMILARITY_THRESHOLD_SOURCE == 0.85


def test_identical_java_files_flagged():
    flags = pair(JAVA_STATS, JAVA_STATS, ".java")
    assert [(f.overall_score, f.advisory) for f in flags] == [(1.0, True)]


def test_renamed_java_with_changed_comments_flagged():
    assert tokenize_source(JAVA_STATS, ".java") == tokenize_source(JAVA_STATS_RENAMED, ".java")
    assert pair(JAVA_STATS, JAVA_STATS_RENAMED, ".java")


def test_different_programs_not_flagged():
    assert not pair(JAVA_STATS, JAVA_STACK, ".java")


def test_same_template_with_different_bodies_not_flagged():
    first = TEMPLATE.format(body=BODY_PRIMES)
    second = TEMPLATE.format(body=BODY_FIBONACCI)
    assert not pair(first, second, ".java")


def test_threshold_is_applied():
    first = TEMPLATE.format(body=BODY_PRIMES)
    second = TEMPLATE.format(body=BODY_FIBONACCI)
    assert pair(first, second, ".java", threshold=0.1)


@pytest.mark.parametrize("file_type", [".py", ".java", ".c", ".cpp", ".js"])
def test_tiny_files_skipped(file_type):
    tiny = "x = 1\ny = 2\nz = x + y\n"
    assert not pair(tiny, tiny, file_type, threshold=0.1)


@pytest.mark.parametrize("file_type", [".py", ".c", ".cpp", ".js"])
def test_identical_files_flagged_per_language(file_type):
    source = PY_PROGRAM if file_type == ".py" else C_PROGRAM
    assert pair(source, source, file_type)


@pytest.mark.parametrize("file_type", [".c", ".cpp"])
def test_preprocessor_lines_ignored(file_type):
    noisy = (
        "#include <stdio.h>\n  #include \"mine.h\"\n# define LIMIT 10 /* spans\n two lines */\n"
        "#define SQUARE(x) \\\n    ((x) * \\\n     (x))\n" + C_PROGRAM + "#ifdef DEBUG\n#endif\n"
    )
    assert tokenize_source(noisy, file_type) == tokenize_source(C_PROGRAM, file_type)


def test_placeholders_keep_keywords_and_common_names():
    tokens = tokenize_source('for (int i = 0; i < n; i++) printf("%d", i);', ".c")
    assert tokens[:4] == ["for", "(", "int", "ID0"]
    assert "ID1" in tokens and "printf" in tokens and "STR" in tokens and "NUM" in tokens


@pytest.mark.parametrize("source, file_type, expected", [
    ('s = "// not /* a comment"; t', ".java", ["ID0", "=", "STR", ";", "ID1"]),
    ('s = """\n" // text\n"""; t', ".java", ["ID0", "=", "STR", ";", "ID1"]),
    ('s = R"x(\n)" /* )x"; t', ".cpp", ["ID0", "=", "STR", ";", "ID1"]),
    ("n = 1'000'000; t", ".cpp", ["ID0", "=", "NUM", ";", "ID1"]),
    ("s = `a ${b} // c\n`; t", ".js", ["ID0", "=", "STR", ";", "ID1"]),
    (r"r = /\/*[']/g; t", ".js", ["ID0", "=", "STR", ";", "ID1"]),
    ("q = a / b / c;", ".js", ["ID0", "=", "ID1", "/", "ID2", "/", "ID3", ";"]),
])
def test_literals(source, file_type, expected):
    assert tokenize_source(source, file_type) == expected


@pytest.mark.parametrize("file_type", [".py", ".java", ".c", ".cpp", ".js"])
@pytest.mark.parametrize("broken", [
    "", "/* never closed", '"never closed', "'", "`", "\\", "#", "def (((\n  x\n y",
    '"""', 'R"(', "\x00\x01 é हिंदी @@@", "(" * 5000,
])
def test_tokenizer_survives_broken_input(file_type, broken):
    source = broken + "\n" + C_PROGRAM
    pair(source, source, file_type)  # must not raise


def test_tokenizer_error_skips_only_that_file(monkeypatch):
    def explode(source, file_type):
        if "BOOM" in source:
            raise RuntimeError("tokenizer bug")
        return tokenize_source(source, file_type)

    monkeypatch.setattr("app.similarity.tokenize_source", explode)
    subs = [
        SubmissionText(student_id=i, submission_id=i, code_cells=[(1, source)])
        for i, source in enumerate(["BOOM", C_PROGRAM, C_PROGRAM])
    ]
    flags = find_similar_source_pairs(subs, ".c")
    assert [(f.submission_id_a, f.submission_id_b) for f in flags] == [(1, 2)]


def test_html_never_compared():
    page = "<html><body>" + "<p>Hello there</p>" * 50 + "</body></html>"
    assert pair(page, page, ".html", threshold=0.0) == []


def item(number: int, file_type: str, source: str = PY_PROGRAM) -> dict:
    return {
        "submission_id": number, "student_id": -number, "file_path": f"main{file_type}",
        "file_type": file_type, "cleaned_text": source, "code_cells": [(1, source)],
        "similarity_flag": None,
    }


@pytest.mark.parametrize("types", [
    (".py", ".ipynb"), (".java", ".cpp"), (".c", ".cpp"), (".html", ".html"),
])
async def test_pipeline_does_not_compare_across_types_or_html(types):
    subs = [item(n, file_type) for n, file_type in enumerate(types, start=1)]
    result = await similarity_check_node({"submissions": subs})
    assert not any(s["similarity_flag"] for s in result["submissions"])
    await engine.dispose()


async def test_pipeline_flags_each_type_group():
    subs = [
        item(1, ".ipynb"), item(2, ".ipynb"), item(3, ".py"), item(4, ".py"),
        item(5, ".c", C_PROGRAM), item(6, ".c", C_PROGRAM),
    ]
    result = await similarity_check_node({"submissions": subs})
    flags = {s["submission_id"]: s["similarity_flag"] for s in result["submissions"]}
    assert [flags[n].advisory for n in range(1, 7)] == [False, False, True, True, True, True]
    # Each partner is of the same type, and notebook wording is as before
    assert (flags[3].submission_id_a, flags[3].submission_id_b) == (3, 4)
    assert flags[1].explanation.startswith("Code match of 100.0% detected with Student ID -2 (")
    assert flags[1].explanation.endswith("across 1 cell(s).")
    assert flags[3].explanation.startswith("Possible copy, please review (marks not changed): 100.0%")
    assert "Student ID -4" in flags[3].explanation
    await engine.dispose()


def make_flag(advisory: bool) -> SimilarityFlag:
    return SimilarityFlag(
        1, 2, 11, 12, 0.93, [],
        "Similar to Student Priya (priya@course.edu, Student ID 2).", advisory=advisory,
    )


def test_advisory_flag_is_absent_from_the_prompt():
    plain = _build_user_prompt("task", "rubric", "code", 10.0, None, file_type=".java")
    flagged = _build_user_prompt("task", "rubric", "code", 10.0, make_flag(True), file_type=".java")
    assert flagged == plain
    assert "priya" not in flagged.lower()
    assert "PLAGIARISM" not in flagged


def test_notebook_flag_stays_in_the_prompt():
    prompt = _build_user_prompt("task", "rubric", "code", 10.0, make_flag(False), file_type=".ipynb")
    assert "PLAGIARISM / COPY CASE DETECTED" in prompt
    assert "priya@course.edu" in prompt


@pytest.mark.parametrize("trustgrade", ["false", "true"])
def test_advisory_flag_leaves_the_grade_unchanged(monkeypatch, trustgrade):
    monkeypatch.setenv("TRUSTGRADE_ENABLED", trustgrade)

    def grade(flag):
        return _parse_grade_result(
            {"marks": 7, "reasoning": "Correct but unclear.", "flagged": False, "flag_reason": None},
            max_marks=10.0, model="m", usage=None, similarity_flag=flag, file_type=".java",
        )

    plain, flagged = grade(None), grade(make_flag(True))
    assert (flagged.marks, flagged.reasoning) == (plain.marks, plain.reasoning) == (7.0, plain.reasoning)
    assert (plain.flagged, plain.flag_reason) == (False, None)
    assert (flagged.flagged, flagged.flag_reason) == (True, make_flag(True).explanation)
