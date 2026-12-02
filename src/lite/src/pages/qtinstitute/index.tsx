import { PersonCard } from '../../components'
import { peopleSorted } from '../../data/people'

export default function Qtinstitute() {
  return (
    <div className="page">
      <section className="page-header">
        <h2>量潮研究院</h2>
        <p className="subtitle">研究与创新载体——把工作经验提炼为可发表、可引用、可教学的成果。</p>
      </section>

      <section className="page-section">
        <h3>核心目标</h3>
        <p>让经验成为研究——工作案例到工作札记、工作手册/工程标准的提炼链向学术成果延伸；与核心客户群（高校经管科研工作者）建立双向关系，研究产生数据需求，数据服务支撑研究。</p>
      </section>

      <section className="page-section">
        <h3>管理团队</h3>
        <div className="team-grid">
          {peopleSorted.filter(p => p.titles.some(t => t.org === 'qtinstitute')).map(p => (
            <PersonCard key={p.id} id={p.id} name={p.name} title={p.titles.find(t => t.org === 'qtinstitute')!.title} />
          ))}
        </div>
      </section>
    </div>
  )
}
