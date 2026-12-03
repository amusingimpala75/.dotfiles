{
  inputs,
  lib,
  ...
}:
{
  imports = [
    inputs.flake-parts.flakeModules.modules
    inputs.nix-darwin.flakeModules.default
  ];

  systems = [
    "aarch64-darwin"
    "aarch64-linux"
    "x86_64-linux"
  ];

  perSystem =
    {
      pkgs,
      ...
    }:
    {
      packages = lib.filterAttrs (_: v: lib.isDerivation v) pkgs.local // {
        emacs-advent-mode = pkgs.emacsPackages.advent-mode;
        emacs-emureader = pkgs.emacsPackages.emureader;
        emacs-org-modern-indent = pkgs.emacsPackages.org-modern-indent;
      };
    };

  flake-file.inputs = {
    flake-parts.url = "github:hercules-ci/flake-parts";

    nix-darwin = {
      url = "github:nix-darwin/nix-darwin/nix-darwin-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixos-anywhere = {
      url = "github:nix-community/nixos-anywhere";
      inputs = {
        nixpkgs.follows = "nixpkgs";
        disko.follows = "";
        nixos-stable.follows = "";
        nixos-images.follows = "";
        nix-vm-test.follows = "";
        treefmt-nix.follows = "";
      };
    };
  };
}
