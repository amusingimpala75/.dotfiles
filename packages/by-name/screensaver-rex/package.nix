{
  lib,
  stdenvNoCC,
  fetchFromGitHub,
  lua,
  nix-update-script,
}:

stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "screensaver-rex";
  version = "0-unstable-2026-12-25";

  src = fetchFromGitHub {
    owner = "kevinswiber";
    repo = "screensaver.rex";
    rev = "6c8eb8ee503b0ff3839bb3d57b39f5542d06fb65";
    hash = "sha256-X1y7EsCUHnevmHk6rZC/pC3h39c4635NCGnKwNj34FM=";
  };

  __structuredAttrs = true;
  strictDeps = true;
  dontBuild = true;

  nativeCheckInputs = [ lua ];
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    sh tests/run.sh lua
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/share/screensaver-rex"
    cp -r lua "$out/share/screensaver-rex/"
    # Entry point for Rex's dofile-based extension configuration.
    cat > "$out/share/screensaver-rex/init.lua" <<EOF
    local dir = "$out/share/screensaver-rex/lua"
    package.path = dir .. "/?.lua;" .. dir .. "/?/init.lua;" .. package.path
    return require("screensaver")
    EOF
    install -Dm644 LICENSE "$out/share/licenses/screensaver-rex/LICENSE"
    runHook postInstall
  '';

  passthru.updateScript = nix-update-script {
    attrPath = finalAttrs.pname;
    extraArgs = [
      "--flake"
      "--version=branch"
    ];
  };

  meta = {
    description = "Idle screensavers in floating panes for Rex";
    homepage = "https://github.com/kevinswiber/screensaver.rex";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
})
