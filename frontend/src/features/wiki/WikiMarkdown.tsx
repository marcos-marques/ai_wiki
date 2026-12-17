/*
 * Renderização do conteúdo curado de uma Pagina_Wiki (task 21.1, R8.2).
 *
 * DECISÃO DE SEGURANÇA: o projeto não inclui nenhuma biblioteca de Markdown
 * (ver package.json — apenas react/react-dom). Para não introduzir uma
 * dependência pesada e, principalmente, para evitar qualquer risco de XSS,
 * NÃO usamos `dangerouslySetInnerHTML`. O conteúdo Markdown curado é exibido
 * como texto pré-formatado, preservando quebras de linha e espaços via a
 * propriedade CSS `white-space: pre-wrap` (classe `wiki-detail__content`).
 *
 * Isso garante que o conteúdo seja legível (mantém a estrutura de linhas,
 * listas e blocos do Markdown) sem interpretar HTML embutido — o texto é
 * sempre escapado pelo React ao ser inserido como filho de um elemento.
 */

export interface WikiMarkdownProps {
  content: string;
}

export function WikiMarkdown({ content }: WikiMarkdownProps) {
  return (
    <div
      className="wiki-detail__content"
      data-testid="wiki-page-content"
      // Texto puro renderizado por React (escapado); sem HTML injetado.
    >
      {content}
    </div>
  );
}

export default WikiMarkdown;
