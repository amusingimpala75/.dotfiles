{
  lib,
  buildNpmPackage,
  fetchFromGitHub,
  nix-update-script,
  pi-coding-agent,
}:
buildNpmPackage (finalAttrs: {
  pname = "pi-typesafe";
  version = "0.19.1";

  src = fetchFromGitHub {
    owner = "DevMortimer";
    repo = "pi-typesafe";
    tag = "v${finalAttrs.version}";
    hash = "sha256-YPFY27Qlih2E3j4E3CLJmvPmmEj2RDukFgQz5c9pOPg=";
  };

  __structuredAttrs = true;
  strictDeps = true;

  npmDepsHash = "sha256-7uRYtZiHbSlYSmuYMH5KR6hEEG0KO+7gnJpIq1Uku4k=";
  npmFlags = [ "--ignore-scripts" ];

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    npm test
    runHook postCheck
  '';

  # Expose the manifest where Pi looks for configured extension directories.
  postInstall = ''
    for entry in package.json extensions dist node_modules; do
      ln -s "$out/lib/node_modules/pi-typesafe/$entry" "$out/$entry"
    done
  '';

  passthru.updateScript = nix-update-script {
    attrPath = "pi-typesafe";
    extraArgs = [ "--flake" ];
  };

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    node --input-type=module <<'EOF'
    import assert from 'node:assert/strict';
    const { discoverAndLoadExtensions } = await import('${pi-coding-agent}/lib/node_modules/pi-monorepo/dist/core/extensions/loader.js');
    const result = await discoverAndLoadExtensions([process.env.out], process.cwd(), process.cwd() + '/empty-agent');
    assert.deepEqual(result.errors, []);
    assert.equal(result.extensions.length, 1);
    assert.ok(result.extensions[0].commands.has('typesafe'));
    EOF
    runHook postInstallCheck
  '';

  meta = {
    description = "TypeSafe AI judgments, login, and playground for Pi";
    homepage = "https://github.com/DevMortimer/pi-typesafe";
    license = lib.licenses.mit;
    platforms = lib.platforms.all;
  };
})
