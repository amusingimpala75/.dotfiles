{
  lib,
  buildNpmPackage,
  fetchFromGitHub,
  coreutils,
  nix,
  nix-update,
  nodejs,
  pi-coding-agent,
  writeShellApplication,
}:
buildNpmPackage (finalAttrs: {
  pname = "pi-warden";
  version = "2.21.12";

  src = fetchFromGitHub {
    owner = "DevMortimer";
    repo = "pi-warden";
    tag = "v${finalAttrs.version}";
    hash = "sha256-kw8HAvLllQPvnUCAVT9JmmqbAfbH8xIVodH0jB4csMs=";
  };

  __structuredAttrs = true;
  strictDeps = true;

  # Upstream's lockfile omits integrity hashes for some nested Pi packages.
  # Regenerate it with passthru.updateScript rather than editing it by hand.
  postPatch = ''
    cp ${./package.json} package.json
    cp ${./package-lock.json} package-lock.json

    # Pi 1.x also emits custom start events, which have no user prompt.
    substituteInPlace src/extension-core.ts \
      --replace-fail 'curateTurnStart(ctx, config, event.prompt)' \
        'curateTurnStart(ctx, config, "prompt" in event ? event.prompt : "")'
  '';

  npmDepsHash = "sha256-zMA38U3LYaEwJSeehIm6UCOYcQzEiXqgu0vv6BpsTtQ=";
  npmFlags = [
    "--ignore-scripts"
    "--omit=peer"
  ];

  preBuild = ''
    mkdir -p node_modules/@earendil-works
    ln -s ${pi-coding-agent}/lib/node_modules/pi-monorepo node_modules/@earendil-works/pi-coding-agent
    ln -s ${pi-coding-agent}/lib/node_modules/pi-monorepo/node_modules/@earendil-works/pi-tui node_modules/@earendil-works/pi-tui
  '';

  postBuild = ''
    rm node_modules/@earendil-works/{pi-coding-agent,pi-tui}
  '';

  # Pi discovers configured extension directories from their root manifest.
  postInstall = ''
    for entry in package.json extensions dist node_modules; do
      ln -s "$out/lib/node_modules/pi-warden/$entry" "$out/$entry"
    done
  '';

  passthru = {
    updateScript = lib.getExe finalAttrs.passthru.update;
    update = writeShellApplication {
      name = "update-pi-warden";
      runtimeInputs = [
        coreutils
        nix
        nix-update
        nodejs
      ];
      text = ''
        package_dir="$PWD/packages/by-name/pi-warden"
        test -f "$package_dir/package.nix"
        work=$(mktemp -d)
        cp "$package_dir"/{package.nix,package.json,package-lock.json} "$work/"
        cleanup() {
          status=$?
          if [ "$status" -ne 0 ]; then
            cp "$work"/{package.nix,package.json,package-lock.json} "$package_dir/"
          fi
          rm -rf "$work"
          exit "$status"
        }
        trap cleanup EXIT

        nix-update --flake --src-only pi-warden "$@"
        src=$(nix build --no-link --print-out-paths .#pi-warden.src)
        mkdir "$work/npm"
        cp "$src/package.json" "$work/npm/"
        chmod u+w "$work/npm/package.json"
        (
          cd "$work/npm"
          export npm_config_cache="$work/cache"
          npm pkg delete 'devDependencies.@earendil-works/pi-coding-agent' 'devDependencies.@earendil-works/pi-tui'
          npm install --package-lock-only --ignore-scripts --no-audit --no-fund --omit=peer
        )
        cp "$work/npm"/{package.json,package-lock.json} "$package_dir/"
        nix-update --flake --version=skip --no-src pi-warden
      '';
    };
  };

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    "$out/bin/pi-warden" --help
    node --input-type=module <<'EOF'
    import assert from 'node:assert/strict';
    const { discoverAndLoadExtensions } = await import('${pi-coding-agent}/lib/node_modules/pi-monorepo/dist/core/extensions/loader.js');
    const result = await discoverAndLoadExtensions([process.env.out], process.cwd(), process.cwd() + '/empty-agent');
    assert.deepEqual(result.errors, []);
    assert.equal(result.extensions.length, 1);
    EOF
    runHook postInstallCheck
  '';

  meta = {
    description = "Runtime guardrails for Pi, Claude Code, and Codex";
    homepage = "https://github.com/DevMortimer/pi-warden";
    license = lib.licenses.mit;
    mainProgram = "pi-warden";
    platforms = lib.platforms.all;
  };
})
