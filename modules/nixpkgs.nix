{
  inputs,
  lib,
  self,
  ...
}:
let
  unstable = final: _: {
    unstable = import inputs.nixpkgs-unstable {
      inherit (final.stdenv.hostPlatform) system;
    };
  };

  overlays = [
    self.overlays.preface

    unstable

    inputs.emacs-overlay.overlays.default
    self.overlays.emacs-packages

    inputs.lumiere.overlays.default

    self.overlays.lib

    self.overlays.by-name
    self.overlays.wrappers

    self.overlays.flatten
  ];
in
{
  flake.modules.generic.nixpkgs =
    { config, ... }:
    {
      options.nixpkgs.allowUnfreeList = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
      };
      config.nixpkgs = {
        config.allowUnfreePredicate = pkg: builtins.elem (lib.getName pkg) config.nixpkgs.allowUnfreeList;
        inherit overlays;
      };
    };

  perSystem =
    { system, ... }:
    {
      _module.args.pkgs = import inputs.nixpkgs {
        inherit overlays system;
      };
    };

  flake-file.inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-26.11";
    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
  };
}
