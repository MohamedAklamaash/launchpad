"""Fix proposals generated from fixture source trees: what each one writes, that it is deterministic, and
that a tree it cannot edit safely gets no proposal."""
import json

from api.fixes.diff import proposal_dict
from api.fixes.model import MODE_EXEC, MODE_FILE, SourceTree
from api.fixes.registry import propose_all


def tree(files: dict[str, str], modes: dict[str, str] | None = None) -> SourceTree:
    return SourceTree(frozenset(files), files.get, modes or {})


def package(**fields) -> str:
    return json.dumps({"name": "demo", "version": "1.0.0", **fields}, indent=2) + "\n"


def by_id(proposals):
    return {p.id: p for p in proposals}


def only(files, **kwargs):
    found = propose_all(tree(files, kwargs.pop("modes", None)), **kwargs)
    assert len(found) == 1, [p.id for p in found]
    return found[0]


def test_node_server_without_a_start_script_gets_one_that_keeps_the_rest_of_package_json():
    original = package(main="src/server.js", dependencies={"express": "^4.19.0"})
    fix = only({"package.json": original, "src/server.js": "require('express')()"})
    assert fix.id == "node-start-script"
    (file,) = fix.files
    assert file.original == original
    assert json.loads(file.content)["scripts"] == {"start": "node src/server.js"}
    assert file.content.startswith(original.rstrip("\n").rsplit("\n}", 1)[0])
    assert file.content.endswith("}\n")


def test_node_start_script_uses_the_files_own_indent():
    original = json.dumps({"name": "demo", "main": "index.js"}, indent="\t") + "\n"
    fix = only({"package.json": original, "index.js": "x"})
    assert '\n\t"scripts": {\n\t\t"start": "node index.js"\n\t}' in fix.files[0].content


def test_node_start_script_is_not_proposed_when_package_json_would_be_reformatted():
    compact = '{"name":"demo","main":"index.js"}\n'
    assert propose_all(tree({"package.json": compact, "index.js": "x"})) == []
    assert propose_all(tree({"package.json": "{ not json", "index.js": "x"})) == []


def test_node_start_script_is_not_proposed_when_one_exists_or_for_a_front_end():
    assert propose_all(tree({"package.json": package(scripts={"start": "node a.js"}), "server.js": "x"})) == []
    front_end = package(dependencies={"react-scripts": "5"}, scripts={"build": "react-scripts build"})
    assert [p.id for p in propose_all(tree({"package.json": front_end, "index.js": "x"}))] == ["static-site-dockerfile"]


def test_next_app_without_scripts_gets_build_and_start():
    fix = only({"package.json": package(dependencies={"next": "15.0.0"})})
    assert json.loads(fix.files[0].content)["scripts"] == {"build": "next build", "start": "next start"}
    assert fix.resolves_refusal


def test_unsupported_node_version_in_engines_and_in_nvmrc_is_pinned():
    in_engines = by_id(propose_all(tree({"package.json": package(engines={"node": "14.x"}, scripts={"start": "x"})})))
    assert json.loads(in_engines["node-version-pin"].files[0].content)["engines"]["node"] == "22.x"
    in_nvmrc = by_id(propose_all(tree({"package.json": package(scripts={"start": "x"}), ".nvmrc": "v12\n"})))
    file = in_nvmrc["node-version-pin"].files[0]
    assert (file.path, file.content, file.original) == (".nvmrc", "22\n", "v12\n")


def test_a_supported_node_version_is_left_alone():
    assert propose_all(tree({"package.json": package(engines={"node": ">=20"}, scripts={"start": "x"})})) == []


def test_flask_without_gunicorn_gets_the_requirement_appended():
    files = {"requirements.txt": "flask==3.0\n", "app.py": "from flask import Flask\napp = Flask(__name__)\n"}
    fix = only(files)
    assert fix.id == "python-server-requirement" and fix.resolves_refusal
    assert fix.files[0].content == "flask==3.0\ngunicorn\n"


def test_requirement_is_appended_on_its_own_line_when_the_file_has_no_final_newline():
    fix = only({"requirements.txt": "flask==3.0", "app.py": "app = Flask(__name__)\n"})
    assert fix.files[0].content == "flask==3.0\ngunicorn\n"


def test_flask_with_gunicorn_and_no_procfile_gets_a_procfile():
    files = {"requirements.txt": "flask\ngunicorn\n", "app.py": "app = Flask(__name__)\n"}
    fix = only(files)
    assert fix.id == "python-procfile"
    assert fix.files[0].content == "web: gunicorn app:app --bind 0.0.0.0:$PORT\n"
    assert propose_all(tree({**files, "Procfile": "web: x\n"})) == []


def test_unsupported_python_version_is_pinned_in_python_version_and_runtime_txt():
    base = {"requirements.txt": "flask\ngunicorn\n", "app.py": "app = Flask(__name__)\n", "Procfile": "web: x\n"}
    pinned = only({**base, ".python-version": "2.7\n"})
    assert (pinned.id, pinned.files[0].content) == ("python-version-pin", "3.12\n")
    runtime = only({**base, "runtime.txt": "python-2.7.18\n"})
    assert runtime.files[0].content == "python-3.12.16\n"


def test_node_front_end_gets_a_dockerfile_and_nginx_conf_using_its_lockfile_and_output_folder():
    files = {
        "package.json": package(dependencies={"vite": "5"}, scripts={"build": "vite build"}),
        "package-lock.json": "{}", "vite.config.js": "export default { build: { outDir: 'public_html' } }",
    }
    fix = only(files)
    dockerfile, conf = fix.files
    assert dockerfile.path == "Dockerfile" and conf.path == "nginx.conf"
    assert "RUN npm ci" in dockerfile.content and "COPY package.json package-lock.json ./" in dockerfile.content
    assert "COPY --from=build /app/public_html /usr/share/nginx/html" in dockerfile.content
    assert "EXPOSE 8080" in dockerfile.content
    assert "try_files $uri $uri/ /index.html;" in conf.content


def test_static_front_end_that_is_not_a_single_page_app_answers_404_for_missing_files():
    files = {"package.json": package(dependencies={"gatsby": "5"}, scripts={"build": "gatsby build"}), "yarn.lock": ""}
    dockerfile, conf = only(files).files
    assert "corepack enable && yarn install --frozen-lockfile" in dockerfile.content and "/app/public " in dockerfile.content
    assert "try_files $uri $uri/ =404;" in conf.content


def test_plain_html_site_gets_a_copy_dockerfile():
    dockerfile, _ = only({"index.html": "<h1>hi</h1>"}).files
    assert dockerfile.content.startswith("FROM nginxinc/nginx-unprivileged")
    assert "COPY . /usr/share/nginx/html" in dockerfile.content


def test_site_with_a_dockerfile_gets_no_static_site_proposal():
    assert "static-site-dockerfile" not in by_id(propose_all(tree({"index.html": "x", "Dockerfile": "FROM x\n"})))


def test_script_run_by_the_procfile_is_made_executable_without_touching_its_text():
    files = {"Procfile": "web: ./start.sh\n", "start.sh": "#!/bin/sh\nexec node server.js\n", "package.json": package(scripts={"start": "x"})}
    fix = only(files, modes={"start.sh": MODE_FILE, "Procfile": MODE_FILE})
    (file,) = fix.files
    assert (file.path, file.mode, file.previous_mode, file.content) == ("start.sh", MODE_EXEC, MODE_FILE, None)
    assert propose_all(tree(files, {"start.sh": MODE_EXEC})) == []
    assert propose_all(tree(files)) == []


def test_executable_bit_is_withheld_where_the_provider_cannot_set_modes():
    files = {"Dockerfile": 'FROM x\nCMD ["./start.sh"]\n', "start.sh": "#!/bin/sh\n", ".dockerignore": "x\n"}
    assert [p.id for p in propose_all(tree(files, {"start.sh": MODE_FILE}))] == ["executable-start-script"]
    assert propose_all(tree(files, {"start.sh": MODE_FILE}), can_set_file_mode=False) == []


def test_dockerignore_follows_the_stack_and_is_not_proposed_when_one_exists():
    files = {"Dockerfile": "FROM x\n", "package.json": package(scripts={"start": "x"})}
    fix = only(files)
    assert fix.id == "dockerignore" and "node_modules\n" in fix.files[0].content and "__pycache__" not in fix.files[0].content
    assert propose_all(tree({**files, ".dockerignore": "node_modules\n"})) == []


def test_a_repository_built_from_its_dockerfile_gets_no_buildpack_fix():
    files = {
        "Dockerfile": "FROM node:22\n", ".dockerignore": "x\n", ".nvmrc": "v12\n", "requirements.txt": "flask\n",
        "package.json": package(main="main.js"), "main.js": "x", ".python-version": "2.7\n", "app.py": "app = Flask(__name__)\n",
    }
    assert propose_all(tree(files)) == []
    assert [p.id for p in propose_all(tree({"Dockerfile": "FROM node:22\n", ".nvmrc": "v12\n"}))] == ["dockerignore"]


def test_proposals_are_deterministic_and_paths_follow_the_build_context():
    files = {"api/package.json": package(main="main.js"), "api/main.js": "x"}
    first = propose_all(tree(files), build_context="api")
    assert first == propose_all(tree(files), build_context="api")
    assert [f.path for f in first[0].files] == ["api/package.json"]
    assert first[0].files[0].original == files["api/package.json"]


def test_diff_preview_numbers_lines_and_marks_mode_only_files():
    original = package(main="main.js")
    fix = only({"package.json": original, "main.js": "x"})
    rows = proposal_dict(fix)["files"][0]["lines"]
    added = [r for r in rows if r["type"] == "add"]
    assert any('"start": "node main.js"' in r["text"] for r in added)
    assert all(r["new_no"] and r["old_no"] is None for r in added)
    assert rows[0]["type"] == "hunk"
    mode_only = proposal_dict(only({"Procfile": "web: ./a.sh\n", "a.sh": "x"}, modes={"a.sh": MODE_FILE}))["files"][0]
    assert (mode_only["status"], mode_only["previous_mode"], mode_only["mode"], mode_only["lines"]) == ("mode", MODE_FILE, MODE_EXEC, [])
    new_file = proposal_dict(only({"index.html": "x"}))["files"][0]
    assert new_file["status"] == "added" and all(r["type"] in ("hunk", "add") for r in new_file["lines"])
