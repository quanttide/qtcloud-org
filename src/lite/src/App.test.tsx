import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import '@testing-library/jest-dom/vitest'
import App from './App'
import { people, orgs } from './data/people'

// 冒烟：外壳（品牌 + 导航）与本批人事数据都必须渲染/存在
describe('组织云 Lite 外壳', () => {
  const renderApp = () => render(<MemoryRouter><App /></MemoryRouter>)

  it('品牌', () => {
    renderApp()
    expect(screen.getAllByText(/量潮组织云 Lite/).length).toBeGreaterThan(0)
  })

  it('导航三入口', () => {
    renderApp()
    for (const label of ['首页', '组织', '人物']) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0)
    }
  })
})

describe('人物数据', () => {
  it('四个组织齐全', () => {
    expect(orgs.map(o => o.id)).toEqual(['qtalliance', 'qttech', 'qtacademy', 'qtinstitute'])
  })

  it('离职人员不再出现', () => {
    const names = people.map(p => p.name)
    for (const gone of ['赵子奕', '李可欣', '黄亮', '王敏华']) {
      expect(names).not.toContain(gone)
    }
  })

  it('本批人事变动已落档', () => {
    const titleOf = (id: string, org: string) =>
      people.find(p => p.id === id)?.titles.find(t => t.org === org)?.title

    expect(titleOf('linliting', 'qtalliance')).toBe('联盟议长')
    expect(titleOf('linliting', 'qttech')).toBe('公司议长')
    expect(titleOf('luoxiyun', 'qtalliance')).toBe('联盟副议长')
    expect(titleOf('mengjinman', 'qttech')).toBe('公司副议长')
    expect(titleOf('qinyuexin', 'qtacademy')).toBe('总裁、议长')
    expect(titleOf('lijiehan', 'qtacademy')).toBe('副总裁、副议长')
    expect(titleOf('linjiaju', 'qtalliance')).toBe('联盟首席顾问、联盟代表')
    expect(titleOf('baoyuhang', 'qtinstitute')).toBe('总裁、理事')
  })

  it('林莉婷不再兼研究院职务', () => {
    const lin = people.find(p => p.id === 'linliting')
    expect(lin?.titles.some(t => t.org === 'qtinstitute')).toBe(false)
  })

  it('罗析芸、孟金曼不再担任实训基地职务', () => {
    for (const id of ['luoxiyun', 'mengjinman']) {
      const p = people.find(x => x.id === id)
      expect(p?.titles.some(t => t.org === 'qtacademy')).toBe(false)
    }
  })
})

afterEach(cleanup)
