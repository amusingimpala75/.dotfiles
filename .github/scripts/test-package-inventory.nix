# Run with: nix eval --impure --json --expr 'let flake = builtins.getFlake
# ("git+file:" + toString ./. + "?shallow=1"); in import ./.github/scripts/test-package-inventory.nix
# { inherit (flake.inputs.nixpkgs) lib; }'
{ lib }:
let
  pkg =
    name: version:
    builtins.derivation {
      inherit name version;
      pname = name;
      system = "x86_64-linux";
      builder = "/not-built";
    };
  installed = pkg "installed" "1";
  service = pkg "service" "2";
  hidden = pkg "disabled" "3";
  nested = pkg "nested" "4";
  baseEmacs = pkg "emacs" "30.2";
  lisp = (pkg "magit" "4.3") // {
    packageRequires = [ lispDependency ];
  };
  lispDependency = (pkg "compat" "30") // {
    packageRequires = [ lisp ];
  };
  defaultInit = (pkg "default" "0.1") // {
    packageRequires = [
      (pkg "only-via-default" "2")
      null
    ];
  };
  emacsEnvironment = (pkg "emacs-with-packages" "30.2") // {
    emacs = baseEmacs;
    explicitRequires = [
      lisp
      defaultInit
      null
    ];
  };
  customEmacs = (pkg "custom-emacs" "30.2") // {
    updateInventoryPackages = [ emacsEnvironment ];
    drvPath = throw "custom wrapper must not be instantiated";
  };
  options = {
    home.packages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
    };
    programs.disabled = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = false;
      };
      package = lib.mkOption {
        type = lib.types.package;
        default = hidden;
      };
    };
    services.example = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = false;
      };
      package = lib.mkOption { type = lib.types.package; };
      extraPackages = lib.mkOption {
        type = lib.types.listOf lib.types.package;
        default = [ ];
      };
    };
    programs.profiles = lib.mkOption {
      type = lib.types.attrsOf (
        lib.types.submodule {
          options.extensions = lib.mkOption {
            type = lib.types.listOf lib.types.package;
            default = [ ];
          };
        }
      );
      default = { };
    };
    # A real recursive type, which must not recurse indefinitely in packageType.
    programs.opaque = lib.mkOption {
      type = lib.types.anything;
      default = { };
    };
    services.removed.enable = lib.mkOption { apply = _: throw "removed option forced"; };
    services.alias.enable = lib.mkOption {
      type = lib.types.bool;
      default = false;
      visible = false;
      apply = _: throw "obsolete alias forced";
    };
    services.split = {
      package = lib.mkOption {
        type = lib.types.package;
        default = throw "disabled split service default forced";
      };
      server.enable = lib.mkEnableOption "server";
    };
    home.stateVersion = lib.mkOption { type = lib.types.str; };
    home.username = lib.mkOption { type = lib.types.str; };
    home.homeDirectory = lib.mkOption { type = lib.types.str; };
  };
  homeModule = { config, ... }: {
    options = lib.recursiveUpdate options {
      programs.contextual = {
        enable = lib.mkEnableOption "contextual";
        # Inspecting this type needs a real user's stateVersion, not a dummy.
        packages = lib.mkOption {
          type =
            if config.home.stateVersion == "26.11" then
              lib.types.listOf lib.types.package
            else
              lib.types.listOf lib.types.str;
          default = [ ];
        };
      };
    };
  };
  homeConfig = {
    home.stateVersion = "26.11";
    home.username = "alice";
    home.homeDirectory = "/home/alice";
    programs.contextual.enable = true;
    home.packages = [
      installed
      installed
    ];
    programs.profiles.default.extensions = [ (pkg "extension" "5") ];
    services.example = {
      enable = true;
      package = service;
      extraPackages = [ nested ];
    };
  };
  home = lib.evalModules {
    modules = [
      homeModule
      homeConfig
    ];
  };
  host = lib.evalModules {
    modules = [
      {
        options.home-manager.users = lib.mkOption {
          type = lib.types.attrsOf (lib.types.submodule homeModule);
          default = { };
        };
        options.environment.systemPackages = lib.mkOption {
          type = lib.types.listOf lib.types.package;
          default = [ ];
        };
      }
      {
        home-manager.users.alice = homeConfig;
        environment.systemPackages = [ installed ];
      }
    ];
  };
  result = import ./package-inventory.nix {
    flake = {
      inputs.nixpkgs = { inherit lib; };
      homeConfigurations.alice = home;
      homeConfigurations.bob = lib.evalModules {
        modules = [
          homeModule
          homeConfig
          {
            home.packages = lib.mkForce [
              customEmacs
              emacsEnvironment
              lisp
            ];
          }
        ];
      };
      packages.aarch64-darwin.custom-emacs = customEmacs;
      nixosConfigurations.host = host;
      packages.x86_64-linux = {
        vendored = pkg "vendored" "6";
        duplicate = pkg "vendored" "6";
        unsupported = (pkg "unsupported" "7") // {
          meta.platforms = [ "aarch64-darwin" ];
          drvPath = throw "unsupported package evaluated";
        };
      };
    };
  };
  names = key: map (p: p.name) result.${key};
in
assert
  names "homeConfigurations/alice" == [
    "installed"
    "extension"
    "nested"
    "service"
  ];
assert
  names "nixosConfigurations/host/home/alice" == [
    "installed"
    "extension"
    "nested"
    "service"
  ];
assert names "nixosConfigurations/host" == [ "installed" ];
assert names "packages/x86_64-linux" == [ "vendored" ];
assert
  map (p: removeAttrs p [ "drvPath" ]) result."packages/aarch64-darwin" == [
    {
      name = "emacs";
      version = "30.2";
    }
    {
      name = "magit";
      version = "4.3";
    }
    {
      name = "compat";
      version = "30";
    }
    {
      name = "only-via-default";
      version = "2";
    }
  ];
assert
  names "homeConfigurations/bob" == [
    "emacs"
    "magit"
    "compat"
    "only-via-default"
    "extension"
    "nested"
    "service"
  ];
assert (builtins.head result."homeConfigurations/alice").drvPath == installed.drvPath;
assert (builtins.head result."packages/aarch64-darwin").drvPath == baseEmacs.drvPath;
result
