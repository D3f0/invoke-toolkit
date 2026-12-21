# Shared by the three shell adapters. Exit nonzero to use the original completion path.
shell=$1 binary=$2 executable=$3 prefix=$4
original_pwd=$PWD
case $prefix in -*) exit 1 ;; esac
case ${INVOKE_COMPLETION_CACHE-} in 0) exit 1 ;; esac
case $prefix in *[!abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-]*) exit 1 ;; esac

# External configs can redirect collection loading to an arbitrary location.
[ -z "${INVOKE_RUNTIME_CONFIG-}${INVOKE_TASKS_SEARCH_ROOT-}${INVOKE_TASKS_COLLECTION_NAME-}" ] || exit 1
[ -n "${HOME-}" ] || exit 1
old_path=$PATH
PATH=/usr/bin:/bin:/usr/sbin:/sbin
cwd=$(pwd -P) || exit 1
case $executable in /*) ;; *) executable=$cwd/$executable ;; esac

# Format names as well as identity, nanosecond timestamps and size, so
# creation/deletion, edits and atomic replacements each change the signature.
stat_files() {
    case $stat_style in
        gnu) stat -L -c '%n:%d:%i:%y:%z:%s' -- "$@" ;;
        bsd) stat -L -f '%N:%d:%i:%.9Fm:%.9Fc:%z' "$@" ;;
    esac
}
if stat -c '%i' / >/dev/null 2>&1; then
    stat_style=gnu
else
    stat_style=bsd
fi

set -- "$executable"
for ext in yaml yml json py; do
    for config in "/etc/invoke.$ext" "$HOME/.invoke.$ext"; do
        if [ -e "$config" ]; then exit 1; fi
    done
done
# Match the default filesystem loader's ancestor search. If it finds no
# collection, only the current directory's local tasks and config are used.
project=$cwd
while :; do
    if [ -f "$project/tasks.py" ]; then
        set -- "$@" "$project/tasks.py"
        break
    fi
    if [ -f "$project/tasks/__init__.py" ]; then
        set -- "$@" "$project/tasks/__init__.py"
        break
    fi
    if [ "$project" = / ]; then
        project=$cwd
        break
    fi
    project=${project%/*}
    project=${project:-/}
done
for file in local_tasks.py invoke.yaml invoke.yml invoke.json invoke.py pyproject.toml; do
    if [ -e "$project/$file" ]; then set -- "$@" "$project/$file"; fi
done
sig=$(stat_files "$@" 2>/dev/null) || exit 1

if command -v sha256sum >/dev/null 2>&1; then
    digest() { sha256sum; }
else
    digest() { shasum -a 256; }
fi
# Only hashes, not environment values, are written to disk.
key=$(printf '%s\0' "$cwd" "$binary" "$executable" "$HOME" "$old_path" \
    "${VIRTUAL_ENV-}" "${CONDA_PREFIX-}" "${PYTHONPATH-}" "${PYTHONHOME-}" \
    "${PYTHONUSERBASE-}" "${PYTHONNOUSERSITE-}" "${INVOKE_COMPLETION_DISABLE_PLUGINS-}" | digest) || exit 1
key=${key%% *}
sig=$(printf '%s' "$sig" | digest) || exit 1
sig=${sig%% *}

old_umask=$(umask)
umask 077
cache=${XDG_CACHE_HOME:-$HOME/.cache}/invoke-toolkit/shell-v1
case $cache in /*) ;; *) exit 1 ;; esac
if [ ! -d "$cache" ]; then mkdir -p "$cache" 2>/dev/null || exit 1; fi
# The directory is private; pin it as cwd before reading or replacing entries.
[ ! -L "$cache" ] && cd -- "$cache" || exit 1
case $stat_style in
    gnu) owner_mode=$(stat -c '%u:%a' .) || exit 1 ;;
    bsd) owner_mode=$(stat -f '%u:%Lp' .) || exit 1 ;;
esac
[ "$owner_mode" = "$(id -u):700" ] || exit 1
now=$(date +%s) || exit 1

emit_names() {
    # Do not use eval, shell word-list expansion, or glob stored candidates.
    # An exact task or alias can already have entered positional completion.
    while IFS= read -r name; do
        case $name in ''|-*|*[!abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-]*) return 1 ;; esac
        if [ "$name" = "$prefix" ]; then return 1; fi
        case $shell:$name in
            bash:"$prefix"*|zsh:*|fish:*) printf '%s\n' "$name" ;;
        esac
    done
}

if [ ! -L "$key" ] && [ -f "$key" ]; then
    {
        if IFS= read -r stored && IFS= read -r created && [ "$stored" = "$sig" ]; then
            case $created in
                ''|*[!0-9]*|0*) ;;
                *)
                    # A short TTL bounds changes the file signatures cannot see,
                    # including installs into site-packages and imported task code.
                    if [ "${#created}" -le 12 ] && [ "$created" -le "$now" ] &&
                        [ "$((now - created))" -lt 10 ]; then
                        emit_names
                        exit $?
                    fi
                    ;;
            esac
        fi
    } < "$key" 2>/dev/null
fi

# The first request and refresh both go through the real completer. Keep the
# signature from before the run so concurrent input edits cannot bless old names.
# Restore the caller's path and umask for task/plugin imports.
names=$(cd -- "$original_pwd" && umask "$old_umask" && PATH=$old_path "$executable" --complete -- "$binary" "") || exit 1
if [ -n "$names" ]; then
    # Validate the entire list before publishing, even when this particular
    # prefix needs the dynamic path. Unsupported output is never cached.
    printf '%s\n' "$names" | (
        while IFS= read -r name; do
            case $name in ''|-*|*[!abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-]*) exit 1 ;; esac
        done
    ) || exit 1
fi
if { [ ! -e "$key" ] || [ -f "$key" ]; } &&
    tmp=$(mktemp .names.XXXXXXXX 2>/dev/null); then
    if ! { printf '%s\n' "$sig" "$now"; [ -z "$names" ] || printf '%s\n' "$names"; } > "$tmp" ||
        ! mv -f "$tmp" "$key" 2>/dev/null; then
        rm -f "$tmp"
    fi
fi
[ -z "$names" ] || printf '%s\n' "$names" | emit_names
