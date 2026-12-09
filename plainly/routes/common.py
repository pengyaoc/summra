"""Plainly's request-scoped database, URL and presentation helpers."""
from flask import request

from plainly.models import author_name_to_slug as author_name_to_slug
from shared.web import get_content_db


def content_db():
    return get_content_db()


def cover_url(cover):
    """Convert a stored cover path into the established frontend URL."""
    if not cover or cover.startswith(('http://', 'https://', '//')):
        return cover
    path = cover.lstrip('/')
    return f'/{path}' if path.startswith('static/') else f'/static/{path}'


def absolute_cover_url(cover):
    url = cover_url(cover)
    return site_origin() + url if url and url.startswith('/static/') else url


def site_origin() -> str:
    """Scheme + host + base path, for absolute URLs (sitemap, canonical links,
    OG tags, JSON-LD). Derived from the live request via PrefixMiddleware so
    it's correct under any deployment (root domain, /summrabook proxy, local
    dev) without hardcoding a domain.
    """
    return request.url_root.rstrip('/')


def build_breadcrumbs(page_type, **kwargs):
    """
    Build breadcrumb data for SEO and navigation.

    Returns list of breadcrumb items with:
    - name: Display text
    - url: Relative URL
    - position: Position in breadcrumb trail (starts at 1)
    """
    breadcrumbs = [
        {'name': 'Home', 'url': '/', 'position': 1}
    ]

    if page_type == 'categories':
        breadcrumbs.append({'name': 'Categories', 'url': '/categories', 'position': 2})

    elif page_type == 'category':
        category = kwargs.get('category')
        breadcrumbs.append({'name': 'Categories', 'url': '/categories', 'position': 2})
        if category:
            breadcrumbs.append({
                'name': category['name'],
                'url': f"/categories/{category['id']}",
                'position': 3
            })

    elif page_type == 'book':
        book = kwargs.get('book')
        if book:
            breadcrumbs.append({'name': 'Discover', 'url': '/discover', 'position': 2})
            breadcrumbs.append({
                'name': book['title'],
                'url': f"/books/{book['slug']}",
                'position': 3
            })

    elif page_type == 'book_summary':
        book = kwargs.get('book')
        if book:
            breadcrumbs.append({'name': 'Discover', 'url': '/discover', 'position': 2})
            breadcrumbs.append({
                'name': book['title'],
                'url': f"/books/{book['slug']}",
                'position': 3
            })
            breadcrumbs.append({
                'name': 'Summary',
                'url': f"/books/{book['slug']}/summary",
                'position': 4
            })

    elif page_type == 'chapter':
        book = kwargs.get('book')
        chapter = kwargs.get('chapter')
        if book:
            breadcrumbs.append({'name': 'Discover', 'url': '/discover', 'position': 2})
            breadcrumbs.append({
                'name': book['title'],
                'url': f"/books/{book['slug']}",
                'position': 3
            })
            if chapter:
                # Use chapter title if available, otherwise fall back to chapter number
                chapter_title = chapter.get('chapter_title')
                chapter_name = (
                    f"{chapter['chapter_number']}. {chapter_title}"
                    if chapter_title
                    else f"Chapter {chapter['chapter_number']}"
                )
                breadcrumbs.append({
                    'name': chapter_name,
                    'url': f"/books/{book['slug']}/chapters/{chapter['chapter_number']}",
                    'position': 4
                })

    elif page_type == 'author':
        author = kwargs.get('author')
        if author:
            author_name = author.get('name', 'Unknown Author')
            author_slug = author_name_to_slug(author_name)
            breadcrumbs.append({
                'name': author_name,
                'url': f"/authors/{author_slug}",
                'position': 2
            })

    elif page_type == 'blog':
        breadcrumbs.append({'name': 'Blog', 'url': '/blog', 'position': 2})

    elif page_type == 'blog-post':
        blog_post = kwargs.get('blog_post')
        breadcrumbs.append({'name': 'Blog', 'url': '/blog', 'position': 2})
        if blog_post:
            breadcrumbs.append({
                'name': blog_post['title'],
                'url': f"/blog/{blog_post['slug']}",
                'position': 3
            })

    return breadcrumbs


def breadcrumbs_to_schema(breadcrumbs):
    """Convert breadcrumbs list to Schema.org BreadcrumbList JSON-LD"""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": crumb['position'],
                "name": crumb['name'],
                "item": f"{site_origin()}{crumb['url']}" if crumb['position'] < len(breadcrumbs) else None
            }
            for crumb in breadcrumbs
        ]
    }
