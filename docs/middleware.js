import { NextResponse } from 'next/server'
import { locales } from 'nextra/locales'

const articles = /^(?:introduction|start|tech|docker|whisperx-manual)$/

export function middleware(request) {
    const url = request.nextUrl.clone()
    const path = url.pathname.replace(/\/$/, '')

    if (path === '/docs') {
        url.pathname = '/docs/introduction'
        if (url.locale === 'ja') url.locale = 'en-US'
        return NextResponse.redirect(url)
    }

    // Japanese has a translated landing page, but documentation is available in English and Chinese.
    const article = path.startsWith('/docs/') ? path.slice('/docs/'.length) : ''
    if (url.locale === 'ja' && articles.test(article)) {
        url.locale = 'en-US'
        return NextResponse.redirect(url)
    }

    // Repair previously published links that pointed to repository paths on the website.
    const legacy = path.match(/^\/docs\/pages\/docs\/([^/.]+)\.(en-US|zh-CN)(?:\.md)?$/)
    if (legacy && articles.test(legacy[1])) {
        url.pathname = '/docs/' + legacy[1]
        url.locale = legacy[2]
        return NextResponse.redirect(url)
    }

    return locales(request)
}
