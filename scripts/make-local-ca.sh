#!/bin/sh
# Mercado360 -- gera a CA local e o certificado do servidor.
#
# POR QUE ISTO EXISTE
# -------------------
# O Service Worker -- que e o que faz a aplicacao abrir sem rede -- so e
# registrado pelo navegador em contexto seguro. Sem HTTPS nao ha offline, e o
# offline e a razao de ser desta aplicacao.
#
# Como a stack roda na rede de casa, nenhuma autoridade publica emite
# certificado para 192.168.x.x. Entao criamos uma autoridade propria: o
# ca.crt e instalado uma vez em cada aparelho da familia, e a partir dai o
# certificado do servidor e aceito normalmente.
#
# USO
# ---
#   ./scripts/make-local-ca.sh 192.168.1.50
#   ./scripts/make-local-ca.sh 192.168.1.50 mercado360.local eliteDesk
#
# Passe TODOS os enderecos pelos quais a aplicacao vai ser acessada. O
# navegador compara o que foi digitado na barra com a lista de nomes do
# certificado; endereco de fora da lista e recusado, mesmo com a CA confiada.
#
# Exige openssl 1.1.1 ou mais novo (por causa do -addext).

set -eu

# O Git Bash no Windows (MSYS) reescreve argumento que comeca com "/" como
# se fosse caminho: "/CN=Mercado360" vira "C:/Program Files/Git/CN=...".
# Estas duas variaveis desligam isso. No Linux elas sao apenas ignoradas.
MSYS_NO_PATHCONV=1
MSYS2_ARG_CONV_EXCL="*"
export MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL

CERT_DIR="${CERT_DIR:-certs}"
DIAS_CA=3650
# 820 dias, de proposito abaixo do limite de 825 que o iOS 13+ e o Chrome
# impoem a certificado de servidor. O iPod com iOS 12 aceitaria mais, mas o
# celular de quem mais usa a lista nao aceitaria.
DIAS_SERVIDOR=820

if [ "$#" -eq 0 ]; then
  cat >&2 <<'USO'
Uso: scripts/make-local-ca.sh <endereco> [endereco...]

  <endereco>  IP ou nome pelo qual a aplicacao sera acessada na rede de casa.
              O primeiro vira o nome principal do certificado.

Exemplos:
  scripts/make-local-ca.sh 192.168.1.50
  scripts/make-local-ca.sh 192.168.1.50 mercado360.local
USO
  exit 2
fi

command -v openssl >/dev/null 2>&1 || {
  echo "openssl nao encontrado. Instale-o e rode de novo." >&2
  exit 1
}

# openssl escreve o progresso da geracao de chave no stderr. Guardamos tudo e
# so imprimimos se o comando falhar: saida limpa no sucesso, erro completo na
# falha.
rodar_openssl() {
  if ! _saida="$(openssl "$@" 2>&1)"; then
    printf '%s
' "$_saida" >&2
    echo >&2
    echo "Falhou em: openssl $1" >&2
    exit 1
  fi
}

PRINCIPAL="$1"
SAN=""
for endereco in "$@"; do
  # Só digitos e pontos => tratamos como IPv4. O resto e nome DNS.
  case "$endereco" in
    *[!0-9.]*) entrada="DNS:$endereco" ;;
    *)         entrada="IP:$endereco" ;;
  esac
  if [ -z "$SAN" ]; then SAN="$entrada"; else SAN="$SAN,$entrada"; fi
done

mkdir -p "$CERT_DIR"
chmod 700 "$CERT_DIR"

if [ -f "$CERT_DIR/ca.crt" ] && [ -f "$CERT_DIR/ca.key" ]; then
  echo "CA local ja existe em $CERT_DIR/ca.crt -- reaproveitando."
  echo "(os aparelhos da familia NAO precisam reinstalar o perfil)"
else
  echo "Criando a CA local (validade: $DIAS_CA dias)..."
  rodar_openssl req -x509 -newkey rsa:4096 -sha256 -nodes \
    -days "$DIAS_CA" \
    -keyout "$CERT_DIR/ca.key" -out "$CERT_DIR/ca.crt" \
    -subj "/CN=Mercado360 CA Local/O=Mercado360" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    2>/dev/null
fi

EXT="$CERT_DIR/.ext.$$"
CSR="$CERT_DIR/.csr.$$"
trap 'rm -f "$EXT" "$CSR"' EXIT INT TERM

# extendedKeyUsage=serverAuth e subjectAltName nao sao opcionais: sem eles o
# iOS ignora o certificado mesmo com a CA marcada como confiavel, e o
# Common Name sozinho nao e mais olhado por navegador nenhum.
cat > "$EXT" <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$SAN
EOF

echo "Emitindo o certificado do servidor para: $SAN"
rodar_openssl req -newkey rsa:2048 -nodes -sha256 \
  -keyout "$CERT_DIR/server.key" -out "$CSR" \
  -subj "/CN=$PRINCIPAL"

rodar_openssl x509 -req -in "$CSR" -sha256 \
  -days "$DIAS_SERVIDOR" \
  -CA "$CERT_DIR/ca.crt" -CAkey "$CERT_DIR/ca.key" -CAcreateserial \
  -out "$CERT_DIR/server.crt" -extfile "$EXT"

chmod 600 "$CERT_DIR/ca.key" "$CERT_DIR/server.key"
chmod 644 "$CERT_DIR/ca.crt" "$CERT_DIR/server.crt"

echo
echo "Pronto. Em $CERT_DIR/:"
echo "  ca.crt      <- instale ESTE nos aparelhos da familia"
echo "  ca.key         a chave da autoridade; nao sai daqui, nao vai para o git"
echo "  server.crt     usado pelo nginx"
echo "  server.key     idem; nao sai daqui"
echo
echo "Confira os nomes aceitos:"
echo "  openssl x509 -in $CERT_DIR/server.crt -noout -text | grep -A1 'Alternative Name'"
