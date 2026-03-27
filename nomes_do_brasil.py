import sqlite3
import asyncio
import httpx
from loguru import logger


class NameFetcherWithCache(object):
    def __init__(self, dbname: str = "nomes.sqlite"):
        self.anos_censo = {2022, 2020, 2010, 2000, 1990, 1980, 1970, 1960,
                           1950, 1940, 1930}
        self.dbname = dbname
        self.con = sqlite3.connect(self.dbname)
        self.cur = self.con.cursor()
        self.UFS = ["Acre", "Alagoas", "Amapá", "Amazonas", "Bahia", "Ceará",
                    "Distrito Federal", "Espírito Santo", "Goiás", "Maranhão",
                    "Mato Grosso", "Mato Grosso do Sul", "Minas Gerais",
                    "Paraná", "Paraíba", "Pará", "Pernambuco", "Piauí",
                    "Rio Grande do Norte", "Rio Grande do Sul",
                    "Rio de Janeiro", "Rondônia", "Roraima", "Santa Catarina",
                    "Sergipe", "São Paulo", "Tocantins"]
        # preenche tabela de municipios se nao existir
        res = self.cur.execute("SELECT name FROM sqlite_master " +
                               "WHERE type='table' AND name='municipios'")
        if res.fetchone() is None:
            res = self.cur.execute(
                """
                CREATE TABLE 'municipios' (
                'id' 'int' PRIMARY KEY, 'nome' 'str',
                'id_uf' 'int', 'nome_uf' 'str')
                """
                )
            municipios = self._fetch_todos_municipios()
            self.cur.executemany("INSERT INTO municipios " +
                                 "VALUES(?, ?, ?, ?)",
                                 municipios)
            self.con.commit()

        # cria tabela de frequencias se nao existir
        res = self.cur.execute("SELECT name FROM sqlite_master " +
                               "WHERE type='table' AND name='frequencias'")
        if res.fetchone() is None:
            res = self.cur.execute(
                """
                CREATE TABLE 'frequencias' (
                'id_local' 'int', 'nome' 'str',
                'tipo_nome' 'str' CHECK (tipo_nome is 'nome' or
                                         tipo_nome is 'sobrenome'),
                'ano' 'int',
                'frequencia' 'int',
                PRIMARY KEY ('id_local', 'nome', 'tipo_nome', 'ano')
                )"""
                )
            self.con.commit()

        # cria tabela de gênero se nao existir
        res = self.cur.execute("SELECT name FROM sqlite_master " +
                               "WHERE type='table' AND name='generos'")
        if res.fetchone() is None:
            res = self.cur.execute(
                """
                CREATE TABLE 'generos' (
                'id_local' 'int', 'nome' 'str',
                'tipo_nome' 'str' CHECK (tipo_nome is 'nome' or
                                         tipo_nome is 'sobrenome'),
                'homens' 'int', 'mulheres' 'int',
                PRIMARY KEY ('id_local', 'nome', 'tipo_nome')
                )"""
                )
            self.con.commit()

        # cria tabela de populacoes se nao existir
        res = self.cur.execute("SELECT name FROM sqlite_master " +
                               "WHERE type='table' AND name='populacoes'")
        if res.fetchone() is None:
            res = self.cur.execute(
                """
                CREATE TABLE 'populacoes' (
                'id_local' 'int', 'ano' 'int', 'populacao' 'int',
                PRIMARY KEY ('id_local', 'ano')
                )"""
                )
            self.con.commit()

        # cria tabela de localizações já extraidas se não existir
        res = self.cur.execute("SELECT name FROM sqlite_master " +
                               "WHERE type='table' AND name='was_dumped'")
        if res.fetchone() is None:
            res = self.cur.execute(
                """
                CREATE TABLE 'was_dumped' (
                'id_local' 'int',
                'tipo_nome' 'str' CHECK (tipo_nome is 'nome' or
                                         tipo_nome is 'sobrenome'),
                'tipo_dump' 'str' CHECK (tipo_dump is 'simples' or
                                         tipo_dump is 'completo'),
                PRIMARY KEY ('id_local', 'tipo_nome')
                )"""
                )
            self.con.commit()

    def _fetch_todos_municipios(self):
        """
        Solicita da API todos os municipios do Brasil no formato
        (<id do municipio>, <nome do municipio>,
         <id da unidade federativa>, <nome da unidade federativa>)
        Conforme a tabela 'municipios' do banco de dados.
        """

        URL = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
        logger.debug("Request to " + URL)
        r = httpx.get(URL)
        assert r.status_code == 200, str(r.status_code) + " from " + URL
        municipios = []
        for municipio in r.json():
            uf = municipio['regiao-imediata']['regiao-intermediaria']['UF']
            municipio_resumido = (municipio["id"], municipio["nome"],
                                  uf["id"], uf["nome"])
            municipios.append(municipio_resumido)
        return municipios

    def _processa_requisicao_nome(self, r: httpx.Request, id_local,
                                  tipo_nome):
        """
        Da requisição retorna dicionário {ano : frequência} para dado nome
        E a quantidade de homens e mulheres
        """
        nome = r.url.path.split("/nome/")[1].split("?")[0]
        if r.status_code == 200:
            freqs = {}
            data = r.json()
            nome = data["nome"]
            freqs[2022] = data["frequencia"]
            freq_atual = freqs[2022]
            homens, mulheres = data["homens"], data["mulheres"]
            if homens is None and mulheres is not None:
                homens = freq_atual - mulheres
            if mulheres is None and homens is not None:
                mulheres = freq_atual - homens
            if "decadas" in data.keys() and data["decadas"] is not None:
                nascimentos = [(int(ano), nasc)
                               for d in data["decadas"]
                               for ano, nasc in d.items()]
            else:
                logger.warning(
                        f"Informação de ano não disponível em {id_local} " +
                        f"para {tipo_nome} {nome}")
                nascimentos = []
            nascimentos.sort(reverse=True)
            for ano, nasc in nascimentos:
                freq_atual = freq_atual-nasc
                freqs[ano] = freq_atual
        elif r.status_code == 404:
            homens, mulheres = None, None
            freqs = None
            logger.warning(f"{tipo_nome} {nome} não disponível em {id_local}")
        else:
            raise RuntimeError(str(r.status_code) + " para nome " + nome)

        return (nome, freqs, (homens, mulheres))

    def _fetch_nome(self, nome, id_local=0,
                    tipo_nome="nome"):
        """
        Solicita da API quantidade de um nome ou sobrenome em um local,
        retornando a frequência em diferentes anos.
        A API informa ano de nascimento, de onde inferimos quantas pessoas
        com aquele nome haviam naquele ano
        ATENÇÃO: O número represanta apenas pessoas nascidas naquele ano vivas
        ainda hoje.
        Retorna um dicionário {'ano': 'frequencia'} com os anos disponíveis
        ou None se nome indisponível no local
        """

        URL = "https://servicodados.ibge.gov.br/api/v3/nomes/2022/nome/"
        URL += f"{nome}?tipo={tipo_nome}&localidade={id_local}"
        logger.debug("request to " + URL)
        r = httpx.get(URL)
        _, freqs, homens_mulheres = self._processa_requisicao_nome(
                r, id_local, tipo_nome)
        return freqs, homens_mulheres

    async def _get_many_urls(self, urls, MAX_RETRIES=10):
        """
        Faz requisições assíncronas de um conjunto de URLs, retentando as
        que falharam até MAX_RETRIES vezes
        Importante para velocidade quando grande número de requisições
        """
        async def log_response(response):
            if response.status_code == 200:
                logger.debug(f"{response.request.url} recebido")
            else:
                logger.warn(f"status {response.status_code} " +
                            f"para {response.request.url}:\n" +
                            f"{await response.aread()}")

        async def get_with_handling(client, url):
            try:
                return await client.get(url)
            except httpx.RequestError:
                return url

        num_urls = len(urls)
        results = []
        num_retries = 0

        transport = httpx.AsyncHTTPTransport(retries=5)
        event_hooks = {'response': [log_response]}

        while len(results) < num_urls and num_retries < MAX_RETRIES:
            logger.debug(f"Inicio do cliente http tentativa {num_retries+1} " +
                         f"({len(results)}/{num_urls})")
            async with httpx.AsyncClient(
                    transport=transport,
                    event_hooks=event_hooks,
                    http2=True) as client:
                # implicit await
                url_batches = [urls[i:i+128] for i in range(0, len(urls), 128)]
                tasks = []
                for batch in url_batches:
                    async with asyncio.TaskGroup() as tg:
                        task_batch = [tg.create_task(
                            get_with_handling(client, url))
                                      for url in batch]
                    # implicit await
                    tasks.extend(task_batch)

            urls = []
            for task in tasks:
                task_result = task.result()
                if type(task_result) is str:  # urls falhas vêm como str
                    urls.append(task_result)
                else:  # inclui na lista de resultados bem sucedidos
                    results.append(task_result)
            num_retries += 1

        if num_retries == MAX_RETRIES:
            raise RuntimeError(f"Falha após {num_retries} tentativas")
        return results

    def _fetch_todos_nomes(self, id_local=0,
                           tipo_nome="nome"):
        """
        Solicita da API a frequência todos os nomes ou sobrenomes de um local
        com o formato (<nome, frequência>)
        """

        nomes = []
        URL = "https://servicodados.ibge.gov.br/api/v3/nomes/"
        URL += f"2022/localidade/{id_local}/ranking/{tipo_nome}"
        logger.debug("Request to "+URL+"?page=1")
        r = httpx.get(URL+"?page=1")
        assert r.status_code == 200, str(r.status_code)+" from "+URL+"?page=1"
        res = r.json()
        num_pages = res["totalPages"]
        nomes.extend([(d["nome"], d["frequencia"]) for d in res["items"]])

        urls = [f"{URL}?page={i}" for i in range(2, num_pages+1)]
        logger.debug("Async batch requests to "+URL+f"?page=2-{num_pages}")
        rs = asyncio.run(self._get_many_urls(urls))

        assert all(map(lambda r: r.status_code == 200,
                       rs)), "Some response was not 200"
        for r in rs:
            nomes.extend([(d["nome"], d["frequencia"])
                          for d in r.json()["items"]])

        return nomes

    def _fetch_populacao_local(self, id_local: int):
        """
        Solicita da API população de um município ao longo dos anos para
        calculo de frequência relativa.
        Retorna dicionário {'ano': 'frequência'}
        """
        URL = "https://servicodados.ibge.gov.br/api/v1/pesquisas/-"
        URL += f"/indicadores/96385/resultados/{id_local}"
        logger.debug("Request to "+URL)
        r = httpx.get(URL)
        populacoes = {int(ano): int(freq)
                      for ano, freq in r.json()[0]["res"][0]["res"].items()}
        return populacoes

    def _nome_local_to_id(self, local):
        """
        Obtém ID segundo IBGE de local dado pelo nome.
        Cidades devem usar o formato "<cidade>@<uf>"
        """
        if local == "Brasil":
            id_local = 0
        elif "@" in local:
            municipio, uf = local.split("@")
            id_local = self.cur.execute(
                    "SELECT id FROM municipios WHERE nome IS (?)" +
                    " and nome_uf IS (?)",
                    (municipio, uf)).fetchone()[0]
        else:
            uf = self.cur.execute(
                    "SELECT id_uf FROM municipios WHERE nome_uf IS (?)",
                    (local,)).fetchone()
            assert uf is not None, "UF não encontrada"
            id_local = uf[0]
        return id_local

    def get_lista_municipios(self, uf=None):
        """Traz municipios do país no formato "<cidade>@<uf>"."""
        municipios = []
        if uf is None:
            res = self.cur.execute("SELECT nome, nome_uf FROM municipios")
        else:
            res = self.cur.execute(
                    "SELECT nome, nome_uf FROM municipios WHERE nome_uf = (?)",
                    (uf,))

        for municipio in res.fetchall():
            municipios.append(f"{municipio[0]}@{municipio[1]}")
        return municipios

    def get_lista_ufs(self):
        """Traz todas o nome de todas as unidades federativas do país"""
        ufs = []
        res = self.cur.execute("SELECT DISTINCT nome_uf FROM municipios")
        for uf in res.fetchall():
            ufs.append(uf[0])
        return ufs

    def _fetch_todos_nomes_completo(self, nomes, id_local, tipo_nome,
                                    MAX_NUM=10_000, MAX_RETRIES=10):
        """
        Faz requisição de dados temporais de todos os nomes de um local
        pode levar muito tempo em cidades/regiões grandes portanto limitado
        em MAX_NUM
        """
        nomes = list(set(nomes))  # duplicate removal
        assert len(nomes) <= MAX_NUM, f"Muitas urls, {len(nomes)} > {MAX_NUM}"

        # gera lista de urls para cada nome
        url_fmt = "https://servicodados.ibge.gov.br"
        url_fmt += "/api/v3/nomes/2022/nome/{nome}"
        url_fmt += "?tipo={tipo_nome}&localidade={id_local}"
        urls = [url_fmt.format(nome=nome,
                               tipo_nome=tipo_nome,
                               id_local=id_local)
                for nome in nomes]

        logger.debug("Async batch requests to names page")
        rs = asyncio.run(self._get_many_urls(urls, MAX_RETRIES))

        result = []
        for i, r in enumerate(rs):
            nome, freqs, homens_mulheres = self._processa_requisicao_nome(
                    r, id_local, tipo_nome)
            result.append((nome, freqs, homens_mulheres))

        return result

    def get_genero_todos_nomes(self, local: str = "Brasil"):
        """
        Traz a frequência de todos os nomes de um local dividido por genero
        (sobrenomes não tem informação de gênero)
        Requer um dump completo
        """
        id_local = self._nome_local_to_id(local)
        tipo_nome = "nome"

        res = self.cur.execute(
                "SELECT tipo_dump FROM was_dumped " +
                "WHERE id_local = (?) and tipo_nome = (?)",
                (id_local, tipo_nome))
        tipo_dump = res.fetchone()

        if tipo_dump is None:  # se não estiver no cache solicita da API
            nomes = self._fetch_todos_nomes(id_local, tipo_nome)

            self.cur.executemany("INSERT OR IGNORE INTO frequencias " +
                                 "VALUES(?, ?, ?, ?, ?)",
                                 [(id_local, n[0], tipo_nome, 2022, n[1])
                                  for n in nomes])
            self.cur.execute("INSERT INTO was_dumped " +
                             "VALUES(?,?,?)", (id_local, tipo_nome, 'simples'))
            self.con.commit()
            tipo_dump = ('simples',)
        elif tipo_dump[0] == 'simples':
            res = self.cur.execute(
                "SELECT nome, frequencia, ano FROM frequencias " +
                "WHERE id_local = (?) and tipo_nome = 'nome'",
                (id_local,))
            nomes = res.fetchall()

        elif tipo_dump[0] == 'completo':
            res = self.cur.execute(
                    "SELECT nome, homens, mulheres FROM generos " +
                    "WHERE id_local = (?)",
                    (id_local,))
            nomes_genero = res.fetchall()
            return nomes_genero

        # se dump simples, solicita da API resto dos dados
        freqs = self._fetch_todos_nomes_completo(
                [nome for nome, _, _ in nomes], id_local, tipo_nome)
        nomes_genero = []
        for nome, freq_list, homens_mulheres in freqs:
            homens, mulheres = homens_mulheres
            nomes_genero.append((nome, homens, mulheres))
            self.cur.execute(
                   "INSERT OR IGNORE INTO " +
                   "generos VALUES(?, ?, ?, ?, ?)",
                   (id_local, nome, tipo_nome, homens, mulheres))
            for ano, freq in freq_list.items():
                self.cur.execute(
                        "INSERT OR IGNORE INTO " +
                        "frequencias VALUES(?, ?, ?, ?, ?)",
                        (id_local, nome, tipo_nome, ano, freq))
        self.cur.execute("UPDATE was_dumped SET tipo_dump =" +
                         " 'completo' WHERE id_local = (?) AND " +
                         "tipo_nome = (?)", (id_local, tipo_nome))
        self.con.commit()
        return nomes_genero


    def get_frequencia_todos_nomes(self, local: str = "Brasil",
                                   tipo_nome: str = "nome",
                                   todos_anos: bool = False):
        """
        Traz a frequência de todos os nomes ou sobrenomes de um local
        no formato (nome, frequência, ano)
        A lista de nomes do IBGE traz a frequência apenas para o ano de
        2022 e para acesso aos outros anos cada nome deve ser acessado
        individualmente. O parametro todos_anos decide se todo nome é acessado
        """

        id_local = self._nome_local_to_id(local)

        res = self.cur.execute(
                "SELECT tipo_dump FROM was_dumped " +
                "WHERE id_local = (?) and tipo_nome = (?)",
                (id_local, tipo_nome))
        tipo_dump = res.fetchone()

        if tipo_dump is None:  # se não estiver no cache solicita da API
            nomes = self._fetch_todos_nomes(id_local, tipo_nome)

            self.cur.executemany("INSERT OR IGNORE INTO frequencias " +
                                 "VALUES(?, ?, ?, ?, ?)",
                                 [(id_local, n[0], tipo_nome, 2022, n[1])
                                  for n in nomes])
            self.cur.execute("INSERT INTO was_dumped " +
                             "VALUES(?,?,?)", (id_local, tipo_nome, 'simples'))
            self.con.commit()
            tipo_dump = 'simples'

            if not todos_anos:  # se apenas 2022 necessário já temos os dados
                nomes = [(nome, freq, 2022) for nome, freq in nomes]
                return nomes

        if not todos_anos:  # se apenas 2022, qualquer dump é suficiente
            res = self.cur.execute(
                    "SELECT nome, frequencia, ano FROM frequencias " +
                    "WHERE id_local = (?) AND tipo_nome = (?) " +
                    "AND ano = (?)",
                    (id_local, tipo_nome, 2022))
            nomes = res.fetchall()
            return nomes
        else:  # para todo ano, dump precisa ser completo
            res = self.cur.execute(
                    "SELECT nome, frequencia, ano FROM frequencias " +
                    "WHERE id_local = (?) AND tipo_nome = (?)",
                    (id_local, tipo_nome))
            nomes = res.fetchall()
            if tipo_dump[0] == 'completo':
                return nomes
            else:  # se dump simples, solicita da API resto dos dados
                freqs = self._fetch_todos_nomes_completo(
                        [nome for nome, _, _ in nomes], id_local, tipo_nome)
                nomes = []
                for nome, freq_list, homens_mulheres in freqs:
                    homens, mulheres = homens_mulheres
                    self.cur.execute(
                           "INSERT OR IGNORE INTO " +
                           "generos VALUES(?, ?, ?, ?, ?)",
                           (id_local, nome, tipo_nome, homens, mulheres))
                    for ano, freq in freq_list.items():
                        nomes.append((nome, freq, ano))
                        self.cur.execute(
                                "INSERT OR IGNORE INTO " +
                                "frequencias VALUES(?, ?, ?, ?, ?)",
                                (id_local, nome, tipo_nome, ano, freq))
                self.cur.execute("UPDATE was_dumped SET tipo_dump =" +
                                 " 'completo' WHERE id_local = (?) AND " +
                                 "tipo_nome = (?)", (id_local, tipo_nome))
                self.con.commit()
                return nomes

    # mortalidade grosseiramente corrige pelo numero de mortes
    def get_frequencia_um_nome(self, nome: str, local: str = "Brasil",
                               tipo_nome: str = "nome", ano: int = 2022,
                               mortalidade: float = 16.8e-3):
        """
        Traz a quantidade de um nome ou sobrenome num local dado um ano.
        Mortalidade grosseiramente corrige por pessoas com aquele nome
        que morreram até a data do censo de 2022
        """

        assert ano in self.anos_censo, f"Ano {ano} não aparece parte no censo"

        id_local = self._nome_local_to_id(local)
        # Verifica se o cache tem o valor
        self.cur.execute("SELECT ano, frequencia FROM frequencias WHERE " +
                         "id_local IS (?) AND nome IS (?) AND " +
                         "tipo_nome IS (?)",
                         (id_local, nome, tipo_nome))
        res = self.cur.fetchall()

        if res:
            freqs = dict(res)
        # se não estiver no cache baixar dados
        if not res or ano not in freqs.keys():
            freqs, homens_mulheres = self._fetch_nome(nome, id_local, tipo_nome)

            homens, mulheres = homens_mulheres
            self.cur.execute(
                   "INSERT OR IGNORE INTO generos VALUES(?, ?, ?, ?, ?)",
                   (id_local, nome, tipo_nome, homens, mulheres))
            # se baixar não tiver dados anotar para não baixar de novo
            if freqs is None:
                self.cur.executemany(
                    "INSERT OR IGNORE INTO frequencias VALUES(?, ?, ?, ?, ?)",
                    [(id_local, nome, tipo_nome, ano_censo, None)
                     for ano_censo in self.anos_censo])
                freqs = {ano_censo: None for ano_censo in self.anos_censo}
            # se baixar tiver dados salvar no cache
            else:
                # se ano indisponível anotar para não baixar de novo
                for ano_censo in self.anos_censo - freqs.keys():
                    freqs[ano_censo] = None
                self.cur.executemany(
                    "INSERT OR IGNORE INTO frequencias VALUES(?, ?, ?, ?, ?)",
                    [(id_local, nome, tipo_nome, ano_censo, freq)
                     for ano_censo, freq in freqs.items()])
            self.con.commit()

        # se ano indisponível, interpolar
        if freqs[ano] is None:

            closest = sorted(list(freqs.items()), key=lambda x: abs(x[0]-ano))
            closest = [d for d in closest if d[1] is not None]
            x = sorted(closest[:2])
            if len(x) == 2:
                freqs[ano] = (x[0][1] + (x[1][1]-x[0][1]) *
                              (ano-x[0][0])/(x[1][0]-x[0][0]))
                logger.warning("frequencia indisponível para " +
                               f"{tipo_nome} {nome} em {ano} em {local}" +
                               ", interpolando")
            else:
                logger.warning("frequencia indisponível para " +
                               f"{tipo_nome} {nome} em {ano} em {local}")

        if freqs[2022] is not None and freqs[ano] is not None:
            freq = freqs[ano] + mortalidade*freqs[2022]*(2022-ano)
        else:
            freq = None

        return freq

    def get_populacao_local(self, local: str = "Brasil", ano: int = 2022):
        """
        Traz população de um local num determinado ano para cálculo de
        freqências relativas
        """
        id_local = self._nome_local_to_id(local)

        assert ano in self.anos_censo, f"Ano {ano} não aparece parte no censo"
        # Verifica se o cache tem o valor
        self.cur.execute("SELECT populacao FROM populacoes WHERE " +
                         "id_local IS (?) AND ano IS (?)",
                         (id_local, ano))
        res = self.cur.fetchone()

        # Se não houver, solicita da API e guarda no banco de dados
        if res is None:
            populacoes = self._fetch_populacao_local(id_local)
            self.cur.executemany(
                "INSERT OR IGNORE INTO populacoes VALUES(?, ?, ?)",
                [(id_local, ano, populacao)
                 for ano, populacao in populacoes.items()])
            self.con.commit()

            populacao = populacoes[ano]
        else:
            populacao = res[0]

        return populacao

    def get_razao_todos_nomes(self, local: str = "Brasil",
                              tipo_nome: str = "nome",
                              todos_anos: bool = False):
        """
        Traz a frequência relativa de todos os nomes ou sobrenomes de um local
        no formato (nome, frequência, ano)
        """
        nomes = self.get_frequencia_todos_nomes(local, tipo_nome, todos_anos)
        populacao = self.get_populacao_local(local, 2022)

        razoes = [(nome, freq/populacao, ano)
                  for nome, freq, ano in nomes if freq is not None]
        return razoes

    def get_razao_um_nome(self, nome: str, local: str = "Brasil",
                          tipo_nome: str = "nome", ano: int = 2022,
                          mortalidade: float = 16.8e-3):
        """
        Traz a frequência relativa de um nome ou sobrenome num local em um ano.
        Mortalidade grosseiramente corrige por pessoas com aquele nome
        que morreram até a data do censo de 2022
        """

        freq = self.get_frequencia_um_nome(nome, local, tipo_nome, ano,
                                           mortalidade)
        if freq is None:
            return None
        populacao = self.get_populacao_local(local, ano)

        return freq/populacao


def estuda_nome_tempo(db, NOME):
    """
    Agrega informações sobre um dado nome no brasil na última década
    """
    print(f"Nro de {NOME} hoje:")
    print(db.get_frequencia_um_nome(NOME, ano=2022))
    print(f"Nro de {NOME} hoje por milhão:")
    print(f"{1e6*db.get_razao_um_nome(NOME, ano=2022):7.1f}")
    print(f"Nro de {NOME} 2010 por milhão (com correção mortalidade):")
    print(f"{1e6*db.get_razao_um_nome(NOME, ano=2010):7.1f}")
    print(f"Nro de {NOME} 2010 por milhão (sem correção mortalidade):")
    print(f"{1e6*db.get_razao_um_nome(NOME, ano=2010, mortalidade=0):7.1f}")
    print(f"Crescimento de {NOME} ult década (com correção mortalidade):")
    print(f"{db.get_frequencia_um_nome(NOME, ano=2022) /
          db.get_frequencia_um_nome(NOME, ano=2010)-1:7.5f}")
    print(f"Crescimento de {NOME} ult década (sem correção mortalidade):")
    print(f"{db.get_frequencia_um_nome(NOME, ano=2022, mortalidade=0) /
          db.get_frequencia_um_nome(NOME, ano=2010, mortalidade=0)-1:7.5f}")


def estuda_taxas_local(db, regiao_local, regiao_global, tipo="nome",
                       freq_threshold=1e-5):
    """
    Busca nomes ou sobrenomes comuns numa cidade em relação a sua UF ou país
    (Na verdade aceita regiões arbitrárias nos dois campos)
    freq_threshold define frequência mínima global para incluir nome na lista,
    evitando assim nomes muito incomuns
    """
    freqs_glob = db.get_razao_todos_nomes(regiao_global, tipo_nome=tipo)
    freqs_loc = db.get_razao_todos_nomes(regiao_local, tipo_nome=tipo)

    nomes_glob = dict([(data[0], data[1]) for data in freqs_glob])
    nomes_loc = dict([(data[0], data[1]) for data in freqs_loc])
    nomes = set(nomes_glob.keys()) & set(nomes_loc.keys())

    rel_freq = []
    for nome in nomes:
        if nomes_glob[nome] > 0.0:
            rel_freq.append((nome, nomes_loc[nome]/nomes_glob[nome],
                             nomes_loc[nome], nomes_glob[nome]))
    rel_freq.sort(key=lambda x: x[1], reverse=True)
    name_space = 12
    out = []
    for nome, taxa, f_loc, f_glo in rel_freq:
        if f_glo >= freq_threshold:  # Evita nomes muito raros
            if taxa >= 1.0:
                out.append(f"{tipo} {nome}{" "*(name_space-len(nome))}" +
                           f" é {taxa:6.3f}x mais comum " +
                           f"em {regiao_local} que em {regiao_global}" +
                           f" ({100*f_loc:.4f}/{100*f_glo:.4f})")
            else:
                out.append(f"{tipo} {nome}{" "*(name_space-len(nome))}" +
                           f" é {1/taxa:6.3f}x MENOS comum " +
                           f"em {regiao_local} que em {regiao_global}" +
                           f" ({100*f_loc:.4f}/{100*f_glo:.4f})")
    return out


def estuda_tendencias_tempo(db, local, ano_inicio, ano_fim=2022,
                            mortalidade=16.8e-3):
    """
    Compara todos os nomes de um local atualmente com de outro ano
    Sobrenome não existe porque é o primeiro censo com esse dado
    """
    tipo = "nome"
    freqs = db.get_razao_todos_nomes(local, tipo_nome=tipo, todos_anos=True)

    novas_razoes = {nome: r for nome, r, ano in freqs if ano == ano_fim}
    antigas_razoes = {nome: r for nome, r, ano in freqs if ano == ano_inicio}
    nomes = set(novas_razoes.keys()) and set(antigas_razoes.keys())

    crescimentos_relativos = [(nome, novas_razoes[nome]/antigas_razoes[nome],
                               novas_razoes[nome], antigas_razoes[nome])
                              for nome in nomes if antigas_razoes[nome] != 0]
    crescimentos_relativos.sort(key=lambda x: x[1], reverse=True)

    name_space = 12
    out = []
    for nome, taxa, freq, freq_antiga in crescimentos_relativos:
        if freq_antiga > 1e-4:
            out.append(f"{tipo} {nome}{" "*(name_space-len(nome))}" +
                       f" é {taxa:6.3f}x mais comum " +
                       f"em 2022 que em {ano_inicio} em {local} "
                       f"({freq:.4f}/{freq_antiga:.4f})")
    return out


if __name__ == "__main__":
    # Exemplos de uso
    db = NameFetcherWithCache()
    cidade = "Catalão@Goiás"
    print("-- DADOS DE NOME EM DIFERENTES ANOS --")
    estuda_nome_tempo(db, "maria")
    print("\n-- GENEROS --")
    generos = db.get_genero_todos_nomes(cidade)
    print("\n-- NOMES LOCAIS --")
    estuda_taxas_local(db, cidade, "Brasil", "nome")
    print("\n-- SOBRENOMES LOCAIS --")
    estuda_taxas_local(db, cidade, "Brasil", "sobrenome")
    print("\n-- TENDÊNCIAS DE NOMES --")
    estuda_tendencias_tempo(db, cidade, 2010, 2022, mortalidade=0)
