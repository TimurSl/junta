{
  description = "Хунта: браузерная стратегия с выборами и войнами для всех";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = {
    self,
    nixpkgs,
  }: let
    systems = ["x86_64-linux" "aarch64-linux"];
    forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
  in {
    packages = forAll (pkgs: rec {
      junta = pkgs.callPackage ./nix/package.nix {};
      default = junta;
    });

    nixosModules.default = import ./nix/module.nix self;
    nixosModules.junta = self.nixosModules.default;

    devShells = forAll (pkgs: {
      default = pkgs.mkShell {packages = [pkgs.python3];};
    });
  };
}
