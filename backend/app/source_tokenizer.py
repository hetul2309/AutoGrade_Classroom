"""
source_tokenizer.py
-------------------
Turns Java, C++, C and JavaScript source into normalized tokens for similarity
detection. This is a scanner, not a parser: it accepts any input, including
code that does not compile.

- Comments are dropped, and for C and C++ so are preprocessor lines.
- String and character literals become STR, numbers become NUM.
- Identifiers become ID0, ID1, ... in order of first appearance, except
  language keywords and common standard-library names.
"""

from __future__ import annotations

import re

_COMMON_C = """
auto break case char const continue default do double else enum extern float for goto if
inline int long register restrict return short signed sizeof static struct switch typedef
union unsigned void volatile while bool true false NULL size_t FILE EOF main argc argv
printf scanf fprintf fscanf sprintf snprintf sscanf puts gets fgets fputs putchar getchar
fopen fclose fread fwrite malloc calloc realloc free memset memcpy memmove memcmp strlen
strcpy strncpy strcat strcmp strncmp strchr strstr atoi atof abs fabs sqrt pow floor ceil
rand srand time exit assert stdin stdout stderr
"""

_CPP = """
alignas alignof and asm catch char8_t char16_t char32_t class concept consteval constexpr
constinit const_cast co_await co_return co_yield decltype delete dynamic_cast explicit
export friend mutable namespace new noexcept not nullptr operator or private protected
public reinterpret_cast requires static_assert static_cast template this thread_local throw
try typeid typename using virtual wchar_t xor override final std cin cout cerr clog endl
getline string wstring vector array deque list map set unordered_map unordered_set multimap
multiset stack queue priority_queue pair tuple make_pair make_tuple first second begin end
rbegin rend size empty clear push_back pop_back emplace_back emplace push pop top front back
insert erase find count sort reverse swap min max accumulate lower_bound upper_bound
unique_ptr shared_ptr make_unique make_shared move length substr to_string stoi stod
resize reserve at iterator
"""

_JAVA = """
abstract assert boolean break byte case catch char class const continue default do double
else enum extends final finally float for goto if implements import instanceof int interface
long native new package private protected public return short static strictfp super switch
synchronized this throw throws transient try void volatile while var record yield sealed
permits true false null main args String System out in err println print printf format Math
abs max min sqrt pow floor ceil round random Scanner next nextInt nextLine nextDouble
hasNext hasNextInt close Integer Long Double Float Boolean Character Object StringBuilder
append toString equals hashCode compareTo charAt substring indexOf length size add get set
put remove contains containsKey containsValue getOrDefault isEmpty clear keySet values
entrySet getKey getValue push pop peek offer poll sort asList stream of valueOf parseInt
parseDouble Arrays Collections List ArrayList LinkedList Map HashMap TreeMap Set HashSet
TreeSet Queue Deque ArrayDeque Stack PriorityQueue Iterator Comparable Comparator Exception
RuntimeException IllegalArgumentException IOException BufferedReader InputStreamReader
readLine java util io lang Override
"""

_JS = """
async await break case catch class const continue debugger default delete do else enum
export extends false finally for from function get if import in instanceof let new null of
return set static super switch this throw true try typeof undefined var void while with
yield NaN Infinity console log error warn info document window globalThis process module
exports require Math abs max min sqrt pow floor ceil round random JSON parse stringify
Object keys values entries assign freeze Array isArray from of push pop shift unshift slice
splice concat join reverse sort indexOf includes find findIndex filter map reduce forEach
some every flat length String Number Boolean Symbol BigInt Map Set WeakMap WeakSet has add
size clear split trim replace charAt charCodeAt fromCharCode toString toFixed parseInt
parseFloat isNaN Promise then resolve reject all setTimeout setInterval clearTimeout fetch
Date now Error RegExp test match getElementById querySelector querySelectorAll
addEventListener createElement appendChild innerHTML textContent value preventDefault
constructor prototype
"""

RESERVED: dict[str, frozenset[str]] = {
    ".c": frozenset(_COMMON_C.split()),
    ".cpp": frozenset((_COMMON_C + _CPP).split()),
    ".java": frozenset(_JAVA.split()),
    ".js": frozenset(_JS.split()),
}

SUPPORTED_TYPES = frozenset(RESERVED)

# Standard names that are also everyday variable names. They are kept only when
# called or accessed as a member, so renaming a variable to or from one of them
# does not hide a copy.
_MEMBER_NAMES = frozenset("""
add at back begin clear count data empty end entries erase find first front get info insert
keys length log match max min pop push put remove reverse second size sort swap test top values
""".split())
_CALL = re.compile(r"\s*\(")

# An unterminated block comment runs to the end of the file, as it would for a compiler.
_BLOCK_COMMENT = r"/\*[\s\S]*?(?:\*/|\Z)"
_LINE_COMMENT = r"//(?:\\\r?\n|[^\n])*"
# Quoted literals stop at the end of the line, so a stray quote cannot swallow the file.
_QUOTED = r'"(?:\\[\s\S]|[^"\\\n])*"|' r"'(?:\\[\s\S]|[^'\\\n])*'"
_NUMBER = r"\.?\d(?:[eEpP][+-]|'(?=\w)|[\w.])*"
# A regex literal. Only tried where JavaScript cannot mean division.
_JS_REGEX = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
_OPERATORS = (
    r">>>=|<<=|>>=|>>>|===|!==|\.\.\.|->\*|<=>|\*\*=|&&=|\|\|=|\?\?=|"
    r"==|!=|<=|>=|&&|\|\||\+\+|--|\+=|-=|\*=|/=|%=|&=|\|=|\^=|<<|>>|->|=>|::|\?\?|\?\.|\*\*"
)


def _build_pattern(file_type: str) -> re.Pattern[str]:
    strings = _QUOTED
    if file_type == ".java":
        strings = r'"""[\s\S]*?(?:"""|\Z)|' + strings
    elif file_type == ".cpp":
        strings = r'(?:u8|[uUL])?R"(?P<delim>[^\s()\\"]{0,16})\([\s\S]*?(?:\)(?P=delim)"|\Z)|' + strings
    elif file_type == ".js":
        strings = r"`(?:\\[\s\S]|[^`\\])*(?:`|\Z)|" + strings

    parts = []
    if file_type in (".c", ".cpp"):
        # A whole directive, including backslash continuations and comments that
        # start on it. Must come first, as it also consumes the leading blanks.
        parts.append(
            rf"(?P<preprocessor>^[ \t]*#(?:\\\r?\n|{_BLOCK_COMMENT}|{_LINE_COMMENT}|[^\n])*)"
        )
    parts += [
        rf"(?P<comment>{_BLOCK_COMMENT}|{_LINE_COMMENT})",
        rf"(?P<string>{strings})",
        rf"(?P<number>{_NUMBER})",
        r"(?P<name>(?:[^\W\d]|\$)(?:\w|\$)*)",
        r"(?P<space>\n|[^\S\n]+)",
        rf"(?P<punct>{_OPERATORS}|.)",
    ]
    return re.compile("|".join(parts), re.MULTILINE)


_PATTERNS = {file_type: _build_pattern(file_type) for file_type in SUPPORTED_TYPES}


def tokenize_source(source: str, file_type: str) -> list[str]:
    """Normalized tokens of a .java, .cpp, .c or .js file."""
    pattern = _PATTERNS[file_type]
    reserved = RESERVED[file_type]
    names: dict[str, str] = {}
    tokens: list[str] = []
    # True where the next "/" starts a regex literal rather than dividing
    regex_allowed = True
    pos = 0

    while pos < len(source):
        if file_type == ".js" and regex_allowed and source[pos] == "/":
            regex = _JS_REGEX.match(source, pos)
            if regex:
                tokens.append("STR")
                regex_allowed = False
                pos = regex.end()
                continue

        match = pattern.match(source, pos)
        pos = match.end()
        kind = match.lastgroup
        text = match.group()

        if kind in ("space", "comment", "preprocessor"):
            continue
        if kind == "string":
            tokens.append("STR")
            regex_allowed = False
        elif kind == "number":
            tokens.append("NUM")
            regex_allowed = False
        elif kind == "name":
            is_standard = text in reserved and (
                text not in _MEMBER_NAMES
                or (tokens and tokens[-1] in (".", "->", "::", "?."))
                or _CALL.match(source, pos)
            )
            if is_standard:
                tokens.append(text)
            else:
                tokens.append(names.setdefault(text, f"ID{len(names)}"))
            regex_allowed = text in ("return", "typeof", "case", "throw", "yield", "await")
        else:
            tokens.append(text)
            regex_allowed = text not in (")", "]", "}", "++", "--")

    return tokens
