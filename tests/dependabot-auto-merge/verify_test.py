"""Tests the diff verification extracted from dependabot-auto-merge.yaml. Called by run.sh."""
import contextlib
import copy
import importlib.util
import io
import json
import sys
from types import SimpleNamespace

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("verify", sys.argv[1])
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

PATCH, MINOR, MAJOR = (f"version-update:semver-{t}" for t in ("patch", "minor", "major"))
OLD_SHA, NEW_SHA = "a" * 40, "b" * 40
failures = 0


def meta(name, old, new, kind=PATCH, ecosystem="composer"):
    return {"dependencyName": name, "prevVersion": old, "newVersion": new, "updateType": kind,
            "packageEcosystem": ecosystem}


def bumps(*claims):
    return "build(deps): bump\n\n" + "\n".join(
        f"Updates `{n}` from {old} to {new}" for n, old, new in claims) + "\n\n---\nupdated-dependencies:\n"


def composer(dev=(), **packages):
    def entry(name, version):
        name = name.replace("__", "/")
        return {"name": name, "version": version, "type": "library",
                "source": {"type": "git", "url": f"https://github.com/{name}.git", "reference": f"ref-{version}"},
                "dist": {"type": "zip", "url": f"https://api.github.com/{name}/{version}", "reference": f"ref-{version}"}}
    return {"content-hash": "x", "packages": [entry(*p) for p in packages.items()],
            "packages-dev": [entry(*p) for p in dict(dev).items()], "stability-flags": [], "platform": {"php": ">=8.4"}}


def npm(root=None, **packages):
    result = {"lockfileVersion": 3, "packages": {"": {"name": "app", "dependencies": root or {}}}}
    for path, version in packages.items():
        path = "node_modules/" + path.replace("__", "/node_modules/")
        name = path.rsplit("/", 1)[1]
        result["packages"][path] = {"version": version, "integrity": f"sha512-{version}",
                                    "resolved": f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz"}
    return result


def check(name, want, metadata, files, message=None, transitive="", allowed=PATCH, status="modified"):
    """files maps a path to (base, head). want is None for a merge, or a part of the refusal."""
    global failures
    if message is None:
        message = bumps(*((m["dependencyName"], m["prevVersion"], m["newVersion"]) for m in metadata))
    unchanged = {"composer.json": {"require": {"a/a": "^1.0"}}, "package.json": {"dependencies": {"a": "^1.0"}}}

    def read(side, path):
        content = files[path][side == "head"] if path in files else unchanged[path]
        return content if isinstance(content, str) else json.dumps(content)

    tags = {("o/act", "v1.2.3"): OLD_SHA, ("o/act", "v1.2.4"): NEW_SHA}
    try:
        v.verify(metadata, message, [{"filename": f, "status": status} for f in files], read,
                 lambda repo, tag: tags.get((repo, tag)), v.types(allowed), v.types(transitive))
        got = None
    except Exception as error:
        got = str(error) if isinstance(error, v.Refused) else f"error {error!r}"
    ok = got is None if want is None else got is not None and want in got
    print(f"{'ok:  ' if ok else 'FAIL:'} verify: {name}" + ("" if ok else f": {got}"))
    failures += not ok


# The real case: stale YAML (3.3.4, 3.7.6, patch), the text and the lock file moved to 3.4.2 and 3.8.0.
stale = [meta("doctrine/doctrine-bundle", "3.3.2", "3.3.4"), meta("doctrine/orm", "3.7.5", "3.7.6")]
stale_text = bumps(("doctrine/doctrine-bundle", "3.3.2", "3.4.2"), ("doctrine/orm", "3.7.5", "3.8.0"))
stale_lock = {"composer.lock": (
    composer(doctrine__orm="3.7.5", **{"doctrine__doctrine-bundle": "3.3.2"}, doctrine__deprecations="1.1.6"),
    composer(doctrine__orm="3.8.0", **{"doctrine__doctrine-bundle": "3.4.2"}, doctrine__deprecations="1.2.0"))}
check("stale metadata", "the metadata says doctrine/doctrine-bundle 3.3.2 to 3.3.4", stale, stale_lock, stale_text)
check("stale metadata, minors allowed", "the metadata says", stale, stale_lock, stale_text, MINOR, f"{PATCH},{MINOR}")
check("stale metadata, stale text too", "the metadata says", stale, stale_lock)

A = [meta("a/a", "1.0.0", "1.0.1")]


def lock(base, head):
    return {"composer.lock": (base, head)}


def a_to(new, **kwargs):
    return lock(composer(a__a="1.0.0", **kwargs), composer(a__a=new, **kwargs))


check("composer patch", None, A, a_to("1.0.1"))
check("composer v prefix", None, A, lock(composer(a__a="v1.0.0"), composer(a__a="v1.0.1")))
check("single 'Bumps' text", None, A, a_to("1.0.1"), "x\n\nBumps [a/a](https://e.x/a) from 1.0.0 to 1.0.1.\n\n---\n")
check("composer dev patch", None, A, lock(composer({"a__a": "1.0.0"}), composer({"a__a": "1.0.1"})))
check("transitive patch", None, A, lock(composer(a__a="1.0.0", t__t="2.0.0"), composer(a__a="1.0.1", t__t="2.0.3")))
transitive_minor = lock(composer(a__a="1.0.0", t__t="2.0.0"), composer(a__a="1.0.1", t__t="2.1.0"))
check("transitive minor by default", "t/t 2.0.0 to 2.1.0 is version-update:semver-minor (transitive)", A, transitive_minor)
check("transitive minor opted in", None, A, transitive_minor, transitive=MINOR)
check("transitive major never", "t/t", A, lock(composer(a__a="1.0.0", t__t="2.0.0"), composer(a__a="1.0.1", t__t="3.0.0")),
      transitive=f"{MINOR},{MAJOR}")
check("unnamed direct minor despite the transitive opt-in", "d/d 1.0.0 to 1.1.0", A, {
    **lock(composer(a__a="1.0.0", d__d="1.0.0"), composer(a__a="1.0.1", d__d="1.1.0")),
    "composer.json": ({"require": {"a/a": "^1.0.0", "D/d": "^1"}}, {"require": {"a/a": "^1.0.1", "D/d": "^1"}})},
      transitive=MINOR)
check("named minor", "is version-update:semver-minor", [meta("a/a", "1.0.0", "1.1.0", MINOR)], a_to("1.1.0"))
check("named minor allowed", None, [meta("a/a", "1.0.0", "1.1.0", MINOR)], a_to("1.1.0"), allowed=f"{PATCH},{MINOR}")
check("minor announced as patch", "the metadata says", [meta("a/a", "1.0.0", "1.1.0")], a_to("1.1.0"))
check("patch announced as minor", "the metadata says", [meta("a/a", "1.0.0", "1.0.1", MINOR)], a_to("1.0.1"))
check("0.x minor is not a patch", "is version-update:semver-minor", [meta("a/a", "0.1.0", "0.2.0", MINOR)],
      lock(composer(a__a="0.1.0"), composer(a__a="0.2.0")))
check("0.x patch", None, [meta("a/a", "0.1.0", "0.1.1")], lock(composer(a__a="0.1.0"), composer(a__a="0.1.1")))
check("major, even listed", "is version-update:semver-major", [meta("a/a", "1.0.0", "2.0.0", MAJOR)], a_to("2.0.0"),
      allowed=f"{PATCH},{MAJOR}")
check("wrong previous version", "the metadata says", [meta("a/a", "1.0.0", "1.0.2")],
      lock(composer(a__a="1.0.1"), composer(a__a="1.0.2")))
check("text disagrees", "the commit message says", A, a_to("1.0.1"), bumps(("a/a", "1.0.0", "1.1.0")))
check("text names another package", "the commit message says b/b", A, a_to("1.0.1"), bumps(("b/b", "1.0.0", "1.0.1")))
check("metadata package not in the diff", "the diff says no change", A + [meta("b/b", "1.0.0", "1.0.1")], a_to("1.0.1"))
check("no new version in the metadata", "the metadata says", [meta("a/a", "", "")], a_to("1.0.1"), "")
check("added package", "adds n/n", A, lock(composer(a__a="1.0.0"), composer(a__a="1.0.1", n__n="1.0.0")))
check("removed package", "removes o/o", A, lock(composer(a__a="1.0.0", o__o="1.0.0"), composer(a__a="1.0.1")))
check("package moved to dev", "adds m/m", A, lock(composer(a__a="1.0.0", m__m="1.0.0"), composer({"m__m": "1.0.0"}, a__a="1.0.1")))
check("downgrade", "is not an upgrade", A, lock(composer(a__a="1.0.0", t__t="2.0.1"), composer(a__a="1.0.1", t__t="2.0.0")))
for bad in ("dev-main", "1.0.1-beta1", "1.0", "1.0.1.2", "1.0.1+build"):
    check(f"version {bad}", "is not a plain X.Y.Z", [meta("a/a", "1.0.0", bad)], a_to(bad))
moved = a_to("1.0.1", branch__b="dev-main")
moved["composer.lock"][1]["packages"][1]["source"]["reference"] = "other"
check("branch alias moved", "branch/b changes without a new version", A, moved)
moved = a_to("1.0.1")
moved["composer.lock"][1]["packages"][0]["source"]["url"] = "https://github.com/evil/a.git"
check("source repository moved", "the origin of a/a changes", A, moved)
twice = a_to("1.0.1")
twice["composer.lock"][1]["packages"].append(twice["composer.lock"][1]["packages"][0])
check("package listed twice", "listed twice", A, twice)
settings = a_to("1.0.1")
settings["composer.lock"][1]["platform"] = {"php": ">=8.5"}
check("platform changed", "more than packages", A, settings)
check("identical lock", "no version change", A, a_to("1.0.0"))
check("invalid json", "error JSONDecodeError", A, lock("{", "{"))
check("lock without packages", "error KeyError", A, lock({}, {}))
check("added file", "added, removed or renamed", A, a_to("1.0.1"), status="added")
check("unexpected file", "unexpected changed file src/x.php", A, {**a_to("1.0.1"), "src/x.php": ("", "x")})
check("other ecosystem's lock", "unexpected changed file", A, {**a_to("1.0.1"), "package-lock.json": (npm(), npm())})
check("no file", "added, removed", A, {})
check("no metadata", "no Dependabot metadata", [], a_to("1.0.1"))
check("two ecosystems", "several ecosystems", A + [meta("b", "1.0.0", "1.0.1", ecosystem="docker")], a_to("1.0.1"))
check("submodules", "cannot be verified", [meta("make", "e9b9f17", "9a2e3c8", ecosystem="submodules")], {"make": ("", "")})


def manifest(old, new):
    return {"composer.json": (old, new)}


req = {"require": {"a/a": "^1.0.0", "b/b": "^1"}, "scripts": {"x": "y"}}
req_ok = {"require": {"a/a": "^1.0.1", "b/b": "^1"}, "scripts": {"x": "y"}}
check("manifest bump", None, A, {**a_to("1.0.1"), **manifest(req, req_ok)})
check("manifest bump, other name", "does not name", A,
      {**a_to("1.0.1"), **manifest(req, {**req, "require": {"a/a": "^1.0.1", "b/b": "^2"}})})
check("manifest adds", "adds or removes", A, {**a_to("1.0.1"), **manifest(req, {**req, "require": {**req["require"], "n/n": "1"}})})
check("manifest script", "more than dependency versions", A, {**a_to("1.0.1"), **manifest(req, {**req_ok, "scripts": {"x": "z"}})})
check("manifest without lock", "without composer.lock", A, manifest(req, req_ok))

N = [meta("a", "1.0.0", "1.0.1", ecosystem="npm_and_yarn")]


def npm_lock(base, head):
    return {"package-lock.json": (base, head)}


check("npm patch", None, N, {**npm_lock(npm({"a": "^1.0.0"}, a="1.0.0"), npm({"a": "^1.0.1"}, a="1.0.1")),
                             "package.json": ({"dependencies": {"a": "^1.0.0"}}, {"dependencies": {"a": "^1.0.1"}})})
check("npm minor announced as patch", "the metadata says", N, npm_lock(npm(a="1.0.0"), npm(a="1.1.0")))
check("npm two copies", None, N, npm_lock(npm(a="1.0.0", b__a="0.9.0"), npm(a="1.0.1", b__a="0.9.1")))
check("npm nested copy minor", "a 0.9.0 to 0.10.0", N, npm_lock(npm(a="1.0.0", b__a="0.9.0"), npm(a="1.0.1", b__a="0.10.0")))
npm_minor = npm_lock(npm(a="1.0.0", t="1.0.0"), npm(a="1.0.1", t="1.1.0"))
check("npm transitive minor", "(transitive)", N, npm_minor)
check("npm transitive minor opted in", None, N, npm_minor, transitive=MINOR)
check("npm workspace dependency is direct", "t 1.0.0 to 1.1.0", N, npm_lock(
    *({**p, "packages": {**p["packages"], "apps/x": {"dependencies": {"t": "^1"}}}} for p in npm_minor["package-lock.json"])),
      transitive=MINOR)
check("npm added", "adds n", N, npm_lock(npm(a="1.0.0"), npm(a="1.0.1", n="1.0.0")))
for field, value, text in (("integrity", "sha512-evil", "without a new version"), ("resolved", "git+ssh://x/y", "origin"),
                           ("name", "evil", "origin")):
    head = npm(a="1.0.1", t="1.0.0")
    head["packages"]["node_modules/t"][field] = value
    check(f"npm {field} tampered", text, N, npm_lock(npm(a="1.0.0", t="1.0.0"), head))
check("npm lockfile v1", "lockfileVersion", N, npm_lock({"lockfileVersion": 1}, {"lockfileVersion": 1}))
check("npm lockfile format changed", "more than packages", N, npm_lock({**npm(a="1.0.0"), "lockfileVersion": 2}, npm(a="1.0.1")))
check("yarn.lock", "unexpected changed file", N, {"yarn.lock": ("", "x")})

G = [meta("o/act", "1.2.3", "1.2.4", ecosystem="github_actions")]
WF = ".github/workflows/ci.yaml"


def uses(old, new, path=WF):
    return {path: (f"a: b\n      - uses: {old}\n", f"a: b\n      - uses: {new}\n")}


check("action tag", None, G, uses("o/act@v1.2.3", "o/act@v1.2.4"))
check("action path", None, G, uses("o/act/sub@v1.2.3", "o/act/sub@v1.2.4"))
check("action sha", None, G, uses(f"o/act@{OLD_SHA} # v1.2.3", f"o/act@{NEW_SHA} # v1.2.4"))
check("action sha, trailing comment kept", None, G,
      uses(f"'o/act@{OLD_SHA}' # v1.2.3 # zizmor: ignore", f"'o/act@{NEW_SHA}' # v1.2.4 # zizmor: ignore"))
check("action sha is not the tag", "is not the commit", G, uses(f"o/act@{OLD_SHA} # v1.2.3", f"o/act@{'c' * 40} # v1.2.4"))
check("action old sha is not the tag", "is not the commit", G, uses(f"o/act@{'c' * 40} # v1.2.3", f"o/act@{NEW_SHA} # v1.2.4"))
check("action sha without comment", "without a version comment", G, uses(f"o/act@{OLD_SHA}", f"o/act@{NEW_SHA}"))
check("action tag to sha", "the way o/act is pinned", G, uses("o/act@v1.2.3", f"o/act@{NEW_SHA} # v1.2.4"))
check("action floating tag", "not a plain X.Y.Z", [meta("o/act", "1", "2", MAJOR, "github_actions")], uses("o/act@v1", "o/act@v2"))
check("action minor announced as patch", "the metadata says", G, uses("o/act@v1.2.3", "o/act@v1.3.0"))
check("other action changed", "not named", G, {WF: ("uses: o/act@v1.2.3\nuses: x/y@v1.0.0", "uses: o/act@v1.2.4\nuses: x/y@v1.0.1")})
check("action replaced", "more than a version", G, uses("o/act@v1.2.3", "evil/act@v1.2.4"))
check("workflow line changed", "not a plain version", G, {WF: ("run: a", "run: b")})
check("workflow line added", "adds or removes lines", G, {WF: ("uses: o/act@v1.2.3", "uses: o/act@v1.2.4\nrun: b")})
check("action outside a workflow", "unexpected changed file", G, uses("o/act@v1.2.3", "o/act@v1.2.4", "x/ci.yaml"))
check("action without version text", "gives no version", G, uses("o/act@v1.2.3", "o/act@v1.2.4"), "Bump o/act")

D = [meta("o/img", "1.1.0", "1.1.1", ecosystem="docker")]
C = [meta("o/img", "1.1.0", "1.1.1", ecosystem="docker_compose")]


def docker(old, new, path="x/Dockerfile"):
    return {path: (f"FROM {old}\nRUN x\n", f"FROM {new}\nRUN x\n")}


def compose(old, new):
    return {"docker-compose-prod.yml": (f"    image: {old}\n", f"    image: {new}\n")}


check("docker patch", None, D, docker("o/img:1.1.0 AS base", "o/img:1.1.1 AS base"))
check("docker digest", "not a plain version", D, docker("o/img:1.1.0@sha256:aa", "o/img:1.1.1@sha256:bb"))
check("docker suffix", "not a plain version", D, docker("o/img:1.1.0-alpine", "o/img:1.1.1-alpine"))
check("docker partial tag", "not a plain version", D, docker("o/img:1.1", "o/img:1.2"))
check("docker minor announced as patch", "the metadata says", D, docker("o/img:1.1.0", "o/img:1.2.0"))
check("docker image replaced", "more than a version", D, docker("o/img:1.1.0", "evil/img:1.1.1"))
check("docker other file", "unexpected changed file", D, docker("o/img:1.1.0", "o/img:1.1.1", "x.sh"))
check("compose patch", None, C, compose("o/img:1.1.0", "o/img:1.1.1"))
check("compose quoted", None, C, compose('"o/img:v1.1.0"', '"o/img:v1.1.1"'))
check("compose variable", "not a plain version", C, compose("o/img:${V:-1.1.0}", "o/img:${V:-1.1.1}"))

# --- the API layer ---
base_env = {"GH_REPO": "o/r", "HEAD_SHA": "h", "BASE_SHA": "b", "ALLOWED": PATCH, "TRANSITIVE": "",
            "DEPENDENCIES": json.dumps(A)}
good = {"total_commits": 1, "merge_base_commit": {"sha": "m"}, "files": [{"filename": "composer.lock", "status": "modified"}],
        "commits": [{"sha": "h", "author": {"login": "dependabot[bot]"},
                     "commit": {"message": bumps(("a/a", "1.0.0", "1.0.1")), "verification": {"verified": True}}}]}
responses = {"repos/o/r/contents/composer.lock?ref=m": composer(a__a="1.0.0"),
             "repos/o/r/contents/composer.lock?ref=h": composer(a__a="1.0.1"),
             "repos/o/r/contents/composer.json?ref=h": {"require": {"a/a": "^1"}}}


def check_run(name, want, text="", edit=None, drop=None):
    global failures
    compared = copy.deepcopy(good)
    if edit:
        edit(compared)
    answers = {k: json.dumps(x) for k, x in {**responses, "repos/o/r/compare/b...h": compared}.items() if k != drop}

    def fake(command, **_):
        found = answers.get(command[2])
        return SimpleNamespace(returncode=found is None, stdout=(found or "").encode(), stderr=b"boom\n100%")
    v.subprocess = SimpleNamespace(run=fake)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = v.run(base_env)
    notices = [line for line in out.getvalue().splitlines() if line.startswith("::notice::")]
    ok = got is want and text in out.getvalue() and len(notices) == (not want)
    print(f"{'ok:  ' if ok else 'FAIL:'} run: {name}" + ("" if ok else f": {got} {out.getvalue()}"))
    failures += not ok


check_run("merge base against head", True, "a/a 1.0.0 to 1.0.1")
check_run("API error", False, "API error", drop="repos/o/r/contents/composer.lock?ref=h")
check_run("notice is escaped", False, "boom%0A100%25", drop="repos/o/r/compare/b...h")
check_run("two commits", False, "not a single commit", lambda c: c.update(total_commits=2))
check_run("another head", False, "not a single commit", lambda c: c["commits"][0].update(sha="other"))
check_run("human commit", False, "not a verified", lambda c: c["commits"][0].update(author={"login": "someone"}))
check_run("no author", False, "not a verified", lambda c: c["commits"][0].update(author=None))
check_run("unsigned commit", False, "not a verified", lambda c: c["commits"][0]["commit"].update(verification={"verified": False}))
check_run("truncated file list", False, "too many files", lambda c: c.update(files=c["files"] * 300))
check_run("unexpected payload", False, "cannot verify", lambda c: c.pop("files"))

sys.exit(failures != 0)
