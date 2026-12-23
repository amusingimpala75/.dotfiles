# Evaluate metadata without building package outputs or enumerating closures.
# Upstream import-from-derivation may still build evaluation-time inputs.
# Include direct package options from
# enabled programs/services, installed packages, and vendored flake outputs.
{
  flake,
  packageOutputs ? flake.packages or { },
}:
let
  lib = flake.inputs.nixpkgs.lib;
  packages =
    value:
    if lib.isDerivation value then
      [ value ]
    else if builtins.isList value then
      lib.concatMap packages value
    else if builtins.isAttrs value then
      lib.concatMap packages (builtins.attrValues value)
    else
      [ ];
  packageType =
    type:
    (type.name or "") == "package"
    || (
      builtins.elem (type.name or "") [
        "listOf"
        "attrsOf"
        "lazyAttrsOf"
        "nullOr"
        "either"
        "unique"
      ]
      && lib.any packageType (builtins.attrValues (type.nestedTypes or { }))
    );
  inventoryType =
    type:
    builtins.elem (type.name or "") [
      "package"
      "submodule"
    ]
    || (
      builtins.elem (type.name or "") [
        "listOf"
        "attrsOf"
        "lazyAttrsOf"
        "nullOr"
      ]
      && lib.any inventoryType (builtins.attrValues (type.nestedTypes or { }))
    );
  typedPackages =
    type: value:
    if value == null then
      [ ]
    else if packageType type then
      packages value
    else if type.name == "submodule" then
      selected true (type.getSubOptions [ ]) value
    else if type.name == "listOf" then
      lib.concatMap (typedPackages type.nestedTypes.elemType) value
    else if
      builtins.elem type.name [
        "attrsOf"
        "lazyAttrsOf"
      ]
    then
      lib.concatMap (typedPackages type.nestedTypes.elemType) (builtins.attrValues value)
    else if type.name == "nullOr" then
      typedPackages type.nestedTypes.elemType value
    else
      [ ];
  enabled =
    options: config:
    if (options.enable.visible or true) != false && (options.enable.isDefined or false) then
      config.enable == true
    else
      lib.any (
        name:
        let
          option = options.${name};
        in
        !lib.isOption option
        && builtins.isAttrs option
        && builtins.hasAttr name config
        && enabled option config.${name}
      ) (builtins.attrNames options);
  selected =
    inherited: options: config:
    if
      (options.enable.visible or true) != false
      && (options.enable.isDefined or false)
      && config.enable == false
    then
      [ ]
    else
      lib.concatLists (
        lib.mapAttrsToList (
          name: option:
          if lib.isOption option then
            if (option.visible or true) == false then
              [ ]
            else if
              inventoryType option.type
              && (inherited || enabled options config || (option.highestPrio or 1500) < 1500)
            then
              # Submodule option schemas may have no default although this user has
              # supplied a value. Also avoid forcing undefined/removed option values.
              let
                value = builtins.tryEval config.${name};
              in
              if option.isDefined then
                typedPackages option.type config.${name}
              else if value.success then
                typedPackages option.type value.value
              else
                [ ]
            else
              [ ]
          else if builtins.isAttrs option && builtins.hasAttr name config then
            selected (
              inherited
              || (
                (options.enable.isDefined or false)
                && (options.enable.visible or true) != false
                && config.enable == true
              )
            ) option config.${name}
          else
            [ ]
        ) options
      );
  metadata = p: {
    name = p.pname or (lib.getName p);
    version = p.version or (lib.getVersion p);
    inherit (p) drvPath;
  };
  # Only traverse the Lisp packageRequires graph, not the full build closure.
  # Deduplicate by package name before collecting derivation metadata.
  emacsLispPackages =
    roots:
    map (entry: entry.package) (
      builtins.genericClosure {
        startSet = map (p: {
          key = p.name;
          package = p;
        }) (builtins.filter (p: p != null) roots);
        operator =
          entry:
          map (p: {
            key = p.name;
            package = p;
          }) (builtins.filter (p: p != null) (entry.package.packageRequires or [ ]));
      }
    );
  packageEntries =
    p:
    if p ? updateInventoryPackages then
      lib.concatMap packageEntries p.updateInventoryPackages
    else if p ? emacs && p ? explicitRequires then
      packageEntries p.emacs
      ++ map metadata (
        builtins.filter (plugin: (plugin.pname or "") != "default") (emacsLispPackages p.explicitRequires)
      )
    else
      [ (metadata p) ];
  inventory =
    evaluated:
    let
      inherit (evaluated) config;
      direct = (config.environment.systemPackages or [ ]) ++ (config.home.packages or [ ]);
      configured =
        lib.concatMap
          (section: selected false (evaluated.options.${section} or { }) (config.${section} or { }))
          [
            "programs"
            "services"
          ];
      entries = lib.concatMap packageEntries (direct ++ configured);
    in
    lib.unique entries;
  hosts =
    kind:
    lib.mapAttrs' (name: evaluated: lib.nameValuePair "${kind}/${name}" (inventory evaluated)) (
      flake.${kind} or { }
    );
  embeddedHomes =
    kind:
    lib.foldlAttrs (
      result: host: evaluated:
      result
      // lib.mapAttrs' (
        user: config:
        lib.nameValuePair "${kind}/${host}/home/${user}" (inventory {
          inherit config;
          # getSubOptions otherwise evaluates a dummy HM user without required
          # stateVersion/username, including defaults that depend on those values.
          options =
            let
              type = evaluated.options.home-manager.users.type;
              contextualType = type.substSubModules (
                type.getSubModules
                ++ [
                  {
                    home = lib.filterAttrs (
                      name: _:
                      builtins.elem name [
                        "stateVersion"
                        "username"
                        "homeDirectory"
                      ]
                    ) config.home;
                  }
                ]
              );
            in
            contextualType.getSubOptions [ ];
        })
      ) (evaluated.config.home-manager.users or { })
    ) { } (flake.${kind} or { });
in
hosts "nixosConfigurations"
// hosts "darwinConfigurations"
// hosts "homeConfigurations"
// embeddedHomes "nixosConfigurations"
// embeddedHomes "darwinConfigurations"
// lib.mapAttrs' (
  system: outputs:
  lib.nameValuePair "packages/${system}" (
    lib.unique (
      lib.concatMap packageEntries (
        builtins.attrValues (
          lib.filterAttrs (_: p: builtins.elem system (p.meta.platforms or [ system ])) outputs
        )
      )
    )
  )
) packageOutputs
