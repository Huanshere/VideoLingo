async function readGitHub(path: string) {
    try {
        const response = await fetch(`https://api.github.com/repos/Huanshere/VideoLingo${path}`, {
            signal: AbortSignal.timeout(5000)
        })
        return response.ok ? await response.json() : null
    } catch {
        return null
    }
}

export async function getLandingProps() {
    const [repo, contributors] = await Promise.all([
        readGitHub(''),
        readGitHub('/contributors?per_page=16')
    ])

    return {
        props: {
            ssg: {
                stars: typeof repo?.stargazers_count === 'number' ? repo.stargazers_count : null,
                contributors: Array.isArray(contributors) ? contributors : []
            }
        },
        revalidate: 60
    }
}
