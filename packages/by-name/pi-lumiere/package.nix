{
  lib,
  lumiere,
  nodejs,
  pi-coding-agent,
  stdenvNoCC,
}:
stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "pi-lumiere";
  inherit (lumiere) src;
  inherit ((lib.importJSON "${finalAttrs.src}/pi-extension/package.json")) version;

  __structuredAttrs = true;
  strictDeps = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    mkdir -p "$out"
    cp pi-extension/{index.ts,mux.ts,review-display.ts,package.json,README.md,LICENSE} "$out/"
    # Pi loads TypeScript directly and supplies the extension's peer dependencies.
    substituteInPlace "$out/package.json" --replace-fail './dist/index.js' './index.ts'

    runHook postInstall
  '';

  nativeInstallCheckInputs = [ nodejs ];
  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck

    node --input-type=module <<'EOF'
    import assert from 'node:assert/strict';
    const { discoverAndLoadExtensions } = await import('${pi-coding-agent}/lib/node_modules/pi-monorepo/dist/core/extensions/loader.js');
    const result = await discoverAndLoadExtensions([process.env.out], process.cwd(), process.cwd() + '/empty-agent');
    assert.deepEqual(result.errors, []);
    assert.equal(result.extensions.length, 1);
    assert.ok(result.extensions[0].commands.has('lumiere'));
    assert.ok(result.extensions[0].tools.has('lumiere_reply'));
    EOF

    runHook postInstallCheck
  '';

  meta = {
    description = "Pi extension for Lumiere diff reviews and review threads";
    homepage = "https://github.com/aduverger/lumiere/tree/main/pi-extension";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
})
