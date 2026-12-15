{ pkgs ? import <nixpkgs> { } }:

pkgs.python3Packages.buildPythonApplication {
  pname = "storyshelf";
  version = "1.2.0";
  format = "other";
  src = ./.;

  nativeBuildInputs = [
    (pkgs.wrapGAppsHook3 or pkgs.wrapGAppsHook)
    pkgs.gobject-introspection
  ];
  buildInputs = [ pkgs.gtk3 pkgs.at-spi2-core pkgs.gsettings-desktop-schemas ];
  propagatedBuildInputs = [ pkgs.python3Packages.pygobject3 ];

  dontWrapGApps = true;
  installPhase = ''
    install -Dm644 app_voices.py $out/${pkgs.python3.sitePackages}/app_voices.py
    install -Dm755 storyshelf.py $out/bin/storyshelf
    install -Dm644 storyshelf.desktop $out/share/applications/storyshelf.desktop
  '';
  preFixup = ''
    makeWrapperArgs+=("''${gappsWrapperArgs[@]}" --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.espeak-ng pkgs.git pkgs.gh ]})
  '';

  meta = {
    description = "Accessible app to write, read and publish stories, poems and novels";
    mainProgram = "storyshelf";
  };
}
