{
  lib,
  python3Packages,
}:
python3Packages.buildPythonApplication {
  pname = "junta";
  version = "0.6.0";
  pyproject = true;

  src = lib.cleanSourceWith {
    src = ../.;
    filter = path: type: let
      base = baseNameOf path;
    in
      !(lib.hasSuffix ".sqlite3" base || base == "result" || base == "__pycache__");
  };

  build-system = [python3Packages.setuptools];

  # тесты только на стандартной библиотеке
  checkPhase = ''
    runHook preCheck
    python -m unittest discover -s tests -t .
    runHook postCheck
  '';

  pythonImportsCheck = ["junta"];

  meta = {
    description = "Хунта: браузерная стратегия с выборами и войнами для всех";
    mainProgram = "junta";
  };
}
