{ pkgs ? import <nixpkgs> { } }:
pkgs.mkShell {
  nativeBuildInputs = [ (pkgs.wrapGAppsHook3 or pkgs.wrapGAppsHook) pkgs.gobject-introspection ];
  buildInputs = [
    (pkgs.python3.withPackages (p: [ p.pygobject3 ]))
    pkgs.gtk3 pkgs.at-spi2-core pkgs.gsettings-desktop-schemas pkgs.espeak-ng
  ];
}
