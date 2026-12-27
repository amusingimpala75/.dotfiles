# Only explicitly declared update policies participate; never guess how to update
# local sources, inherited versions, or packages with special dependency caches.
{
  flake,
  system ? builtins.currentSystem,
}:
let
  lib = flake.inputs.nixpkgs.lib;
  packages = flake.packages.${system};
  vendored = builtins.readDir (flake.outPath + "/packages/by-name");
in
{
  nixpkgs = toString flake.inputs.nixpkgs.outPath;
  packages = builtins.filter (
    name:
    builtins.hasAttr name packages
    && packages.${name} ? updateScript
    && lib.meta.availableOn (lib.systems.elaborate system) packages.${name}
  ) (builtins.attrNames vendored);
}
