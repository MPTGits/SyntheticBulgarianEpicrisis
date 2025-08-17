import openparse
from openparse.cli import download_unitable_weights

# download_unitable_weights()
basic_doc_path = "/Users/martintodorov/Documents/SyntheticEpicrisis/КП-2023-050.1.pdf"
# parser = openparse.DocumentParser()
# parsed_basic_doc = parser.parse(basic_doc_path)

parser = openparse.DocumentParser(
        table_args={
            "parsing_algorithm": "unitable",
            "min_table_confidence": 0.8,
        },
)
parsed_nodes = parser.parse(basic_doc_path)
table_nodes = [node for node in parsed_nodes.nodes if "table" in node.variant]
for node in table_nodes:
    print(node)

