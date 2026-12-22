from app.recognizers.br import validate_cnpj, validate_cns, validate_cpf, validate_pis, validate_titulo_eleitor


def test_cpf():
    assert validate_cpf("529.982.247-25")
    assert validate_cpf("52998224725")
    assert not validate_cpf("529.982.247-26")
    assert not validate_cpf("111.111.111-11")


def test_cnpj_numerico_e_alfanumerico():
    assert validate_cnpj("11.222.333/0001-81")
    assert not validate_cnpj("11.222.333/0001-82")
    # exemplo oficial da Receita Federal para o CNPJ alfanumérico
    assert validate_cnpj("12.ABC.345/01DE-35")
    assert not validate_cnpj("12.ABC.345/01DE-36")


def test_pis():
    assert validate_pis("120.56412.54-5")
    assert not validate_pis("120.56412.54-0")


def test_titulo_eleitor():
    assert validate_titulo_eleitor("1023 8501 0671")
    assert validate_titulo_eleitor("004276010191")
    assert not validate_titulo_eleitor("004276010192")


def test_cns():
    assert validate_cns("700 0000 0000 0005")
    assert not validate_cns("700 0000 0000 0006")
