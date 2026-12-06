"""Treat vector-index rows as hints; derive every exposed field from current files."""
from governance.context_files import read_project_file


def hydrate_index_item(project, item, query_tokens):
    start, end = item.get('start_line'), item.get('end_line')
    if type(start) is not int or type(end) is not int or not 1 <= start <= end:
        raise ValueError('Invalid indexed source line range.')
    text, source = read_project_file(project, item['file_path'])
    lines = text.splitlines()
    if end > len(lines):
        raise ValueError('Indexed source lines no longer exist.')
    end = min(end, start + 79)
    snippet = '\n'.join(lines[start - 1:end])
    location = f"{source['path']}#L{start}-L{end}"
    return {'type': 'DOCS' if source['path'].endswith('.md') else 'CODE',
        'category': 'VERIFIED_FILE', 'title': location, 'content': snippet,
        'score': sum(token in snippet.lower() for token in query_tokens) + 1,
        'source': location, 'file_path': source['path'], 'symbol_name': None,
        'start_line': start, 'end_line': end, 'read_sources': [source]}
