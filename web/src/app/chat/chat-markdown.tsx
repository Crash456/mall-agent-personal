import type { ElementContent, Root } from "hast";
import { memo } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { visit } from "unist-util-visit";

import styles from "./chat-markdown.module.css";

const components: Components = {
  table({ node: _node, ...props }) {
    return (
      <div className={styles.tableScroll} role="region" aria-label="回复中的表格" tabIndex={0}>
        <table {...props} />
      </div>
    );
  },
};

// Recover bold text when the model inserts a space before the closing **.
// Parsed code spans and code blocks keep their literal text.
function repairBoldSpacing() {
  return (tree: Root) => {
    visit(tree, "text", (node, index, parent) => {
      if (index === undefined || !parent) return;
      if (parent.type === "element" && parent.tagName === "code") return;

      const parts = node.value.split(/(?<!\*)\*\*((?!\s)[^*\n]*?[^\s*])[ \t]+\*\*(?!\*)/g);
      if (parts.length === 1) return;

      const replacement = parts.map<ElementContent>((value, partIndex) => {
        const text = { type: "text" as const, value };
        return partIndex % 2 === 0
          ? text
          : { type: "element", tagName: "strong", properties: {}, children: [text] };
      });
      parent.children.splice(index, 1, ...replacement);
      return index + replacement.length;
    });
  };
}

export const ChatMarkdown = memo(function ChatMarkdown({ content }: { content: string }) {
  return (
    <div className={styles.markdown}>
      <Markdown
        components={components}
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[repairBoldSpacing]}
        skipHtml
      >
        {content}
      </Markdown>
    </div>
  );
});
