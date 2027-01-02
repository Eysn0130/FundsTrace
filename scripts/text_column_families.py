"""Count the value families a question about a column's texts can draw on ("what do these texts describe?").

A value without its numbers, days, names and codes is a value family (ruling of 2027-01-02): at most `CAP` cases of a
side hold it, and the N a confidence may name is the largest number of columns that share no family. Words of one family stand together with "/" below; a word no list holds
gives no family and is only reported. The lists register families, they are no cases: a family used in practice is
spent, and a sealed set is written by somebody who takes no part in the question.

    python scripts/text_column_families.py            what the lists can carry, practice not taken out
    python scripts/text_column_families.py FILE       families of the texts in FILE, one text a line; counts only
"""
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.decisions import text_column  # noqa: E402

CAP = 5        # cases of one family
NEEDED = 300   # accepted, and refused
FAMILIES = 60  # the fewest N of each

# "/" joins the words of one family.
PURPOSE = """工资/薪水/薪资/薪酬 奖金/年终奖 绩效 津贴/补贴/补助 加班费 提成 报销 差旅费 房租/租金 押金 定金/订金 货款 材料款/材料费
工程款 劳务费 运费/运输费 装修款/装修费 水费 电费 燃气费/煤气费 物业费 取暖费/暖气费 话费/电话费 宽带费/网费 停车费 油费/加油 车款/购车款 修车费
保险费/保费 理赔款 医药费/药费 住院费 体检费 学费 培训费 书本费/教材费 伙食费/餐费/饭钱 生活费 抚养费 赡养费 彩礼 礼金/份子钱 红包 捐款
会费 党费 工会费 税款 社保 公积金 养老金/退休金 借款 还款/还钱 利息 手续费 佣金 分红 投资款 股权转让款 保证金 违约金 赔偿款/赔偿金
罚款 诉讼费 律师费 咨询费 设计费 广告费 服务费 租车费 机票 住宿费/房费 旅游费/团费 烟酒 茶叶 水果 服装 家具 家电 手机款 电脑款
软件费 游戏充值 会员费 快递费 仓储费 加工费 模具费 设备款 配件款 化肥 饲料 种子 买牛款 粮食款 地租/土地租金 承包费 管理费 代垫款/垫付
往来款 备用金 尾款 首付款/首付 购房款/房款 中介费 契税 维修基金 月供/房贷 车贷 信用卡还款 工程进度款 质保金 稿费 讲课费 评审费
考试费 报名费 签证费 助学金 奖学金 救助款 低保金 抚恤金 丧葬费 彩票 宠物 美容 健身卡 摄影费 婚庆 月嫂 保洁费 搬家费 印刷费 检测费
公证费 评估费 审计费 招标费/投标费 标书费 专利费 翻译费 安装费 拆迁款/拆迁费 征地款 青苗费 钢材款 水泥款 木材款 沙石款 混凝土款 油漆款 瓷砖款
电缆款 玻璃款 布料款 海鲜款 蔬菜款 猪肉款 牛奶款 鸡蛋款 大米款 酒水款 花卉 苗木款 吊车费 挖机费 脚手架 误工费 护理费 手术费 幼儿园费/托费
午托费 校服 班费 夏令营 驾校费 过路费 违章费 年检费 挂靠费 加盟费 转让费 摊位费 场地费 演出费 道具费 直播 代购 集资 众筹 合伙款 退股款 遗产 稿酬
零花钱 压岁钱 孝敬钱 满月礼 随礼 看病钱 路费 水电费 垃圾费 排污费 绿化费 电梯费 门禁卡 车位费 钥匙款 眼镜款 首饰款 黄金款 化妆品 奶粉 玩具 乐器 家教费 论文费 版面费
渔具 农药 农机款 大棚款 鱼苗 鸡苗 猪崽 羊款 收割费 打井费 灌溉费 柴火 煤款 柴油款 液化气 氧气瓶 焊条 五金款 轴承 电机款 水泵 阀门 管材 保温材料 防水款 门窗款 地板款 橱柜 卫浴 窗帘 床垫 灯具款 空调款 电视款
冰箱款 洗衣机 热水器 监控款 打印机 复印纸 办公用品 印章 名片 锦旗 展柜 货架 包装盒 纸箱款 吨袋 托盘 叉车 轮胎款 机油 电瓶 充电桩 车衣 牌照 代驾 拖车费 船票 火车票 门票 露营 球拍 渔船 泳衣 童车 尿不湿 月子中心 疫苗
假牙 助听器 轮椅 按摩 针灸 中药材 保健品 蜂蜜 粽子 月饼 年货 羊肉 火锅底料 调料 食用油 面粉 豆腐 咸菜 墓地 祭品 香火 风水 算命 族谱 修路捐 修庙 球队赞助 演讲稿 字画 古董 邮票 钱币收藏 盆景 鱼缸 猫粮 狗粮
""".split()
CHANNEL = """手机银行/手机 网上银行/网银 柜面/柜台 自助设备/ATM POS 电话银行 微信 支付宝 云闪付 银联 快捷支付 扫码 二代支付 大额系统 小额系统 超级网银 银企直连 批量 智能柜员机 短信银行
智能终端 第三方支付 代理行 农信银 电视银行 微信银行 移动展业 开放银行 网联 核心系统 自动柜员 存折机 助农点 数字人民币 代发系统""".split()
HOLDER = """教师 医生 护士 司机 会计 出纳 厨师 保安 学生 农民 工人 律师 军人 警察 公务员 个体户 退休 无业 自由职业 工程师 销售员 服务员 快递员 电工 焊工 木工 瓦工 保姆 演员 记者 编辑 设计师
程序员 翻译 导游 船员 渔民 牧民 矿工 裁缝 理发师 药剂师 家庭主妇 经理 董事长 监事 股东 法人代表 文员 采购员 仓管员 质检员""".split()
TRADE = """餐饮 超市 加油站 药店 医院 酒店 服装店 珠宝店 电器店 书店 家具店 建材店 汽车销售 汽车维修 洗车 美发 影院 健身房 旅行社 航空 铁路 出租车 公交 高速公路 停车场 学校 培训机构 幼儿园 房地产 物业
保险 证券 典当 拍卖 通讯 网络服务 水务 电力 燃气 批发 便利店 百货 五金 花店 宠物店 眼镜店 母婴店 烟酒店 茶庄 面包店 水果店 菜市场 养殖 种植 采矿 化工 纺织 印刷 造纸 机械制造 食品加工 仓储 物流 邮政
广告 会展 咨询 律师事务所 会计师事务所 慈善 宗教 体育场馆 游乐园 博物馆 网吧 洗浴 足疗 棋牌 酒吧 婚介 家政 搬家公司 维修店 软件开发 影视制作 建筑 装饰 园林 环保 殡葬""".split()
RECORD = """借记卡 信用卡 存折 存单 对公账户 一类户 二类户 三类户 基本户 一般户 专用户 临时户 活期 定期 通知存款 理财账户 保证金户 内部户 虚拟卡 联名卡 社保卡 工资卡 附属卡 金卡 白金卡 普卡 身份证 护照 军官证 户口簿 港澳通行证
营业执照 驾驶证 普通客户 贵宾客户 私人银行客户 潜在客户 低风险 中风险 高风险 男 女 已婚 未婚 本科 大专 高中 硕士 博士 财务部 市场部 人事部 采购部 生产部 研发部 总经办 后勤部 营业部""".split()
PRODUCT = """日日盈 天天利 季季红 安心存 聚财宝 惠农贷 装修贷 消费贷 经营贷 税易贷 助学贷 大额存单 国债 货币基金 债券基金 股票基金 指数基金 黄金积存 纸黄金 养老理财 结构性存款 零存整取 整存整取 存本取息 教育储蓄 协定存款 七天通知
分红险 年金险 重疾险 意外险 车险 万能险 家财险""".split()
ABOUT = """账户长期不动 资料待更新 证件过期 代理人办理 已签约网银 未签约短信 联系不上本人 地址有变 预留印鉴变更 受益人登记 联名持有 关联企业 集团户 代理开立 非面签 已核身 免年费 限额调整 名单客户 重点关注 员工账户 异地开立
存量账户 新开户首月 休眠 久悬 纸质对账 电子对账 寄送账单 拒收短信 已留指纹""".split()
# The same texts stand under a remark's heading in one export and under the kind of a posting in another.
EITHER = """转账/转帐 汇款 消费 取款/取现 存款/存现 代付 代收 缴费 结息 收费 划转 圈存 兑付 贴现 充值 提现 付款 收款 入账 扣款 支付 代发 代扣 转存 转入 转出 跨行 同城 异地 现金 支票 本票 汇票 托收 委托收款 信用证
开户 销户 换卡 挂失 补卡 年费 工本费 短信费 申购 赎回 认购 派息 放款 贷款 贷款发放 贷款归还 购汇 结汇 外汇 网购 购物 投资 理财 其他/其它 无 正常 普通 备用 业务 日常 往来 批扣 轧差 清算 归集 下拨 调拨 头寸""".split()
KINDS = {"purpose (remark: accepted)": PURPOSE, "channel": CHANNEL, "person or office of the holder": HOLDER, "trade of a shop": TRADE,
         "card, paper, client": RECORD, "product": PRODUCT,
         "note on the account or client": ABOUT, "either (cannot be told)": EITHER}


def folded(text):
    text = unicodedata.normalize("NFKC", str(text)).upper().replace("帐", "账")
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "CZPS")


def lexicon():
    """Word -> family (kind, first word of its group). A word two lists hold cannot tell them apart."""
    found = {}
    for kind, groups in KINDS.items():
        for group in groups:
            words = [folded(word) for word in group.split("/")]
            for word in words:
                found.setdefault(word, set()).add((kind, words[0]))
    return found


def family(text, known, pattern):
    """The registered words of a text, longest first; empty where no list holds any."""
    return frozenset(name for word in pattern.findall(folded(text)) for name in known[word])


_PAID_FOR = re.compile("(?:款|费|金|租|钱|礼|税|捐|薪|薪水|薪资|薪酬|绩效|津贴|工资|报销|提成|分红|房贷|车贷|月供|社保|地租|彩礼|遗产|集资|众筹|话费)$")
# Usual as a purpose and as something else, whatever they end in (ruling of 2027-01-02).
_TWO = {"红包", "利息", "手续费", "还款", "往来款", "保证金", "佣金", "服务费", "管理费", "备用金", "养老金", "公积金"}
# 款 or 费 behind a word of its own; 金 is left out (基金, 黄金, 年金 and names end in it).
_RULE = re.compile(r"[一-鿿]{1,8}[款费]")
_NO_PURPOSE = re.compile(".*(?:存款|贷款)|.*(?:年|工本|短信)费|(?:[存汇取提贷放扣收付退还转拨划打回拒催欠借]|贷款归|委托收|银行)款|(?:消|收|缴|免|计|扣|续|付|代收|代缴|自|公|旅|耗|浪|经|学)费")


def by_rule(texts):
    """The rule under test: every text that is not of a listed kind ends in 款 or 费 behind another word, so the column is a remark."""
    left = [text for text in map(folded, texts) if text.lower() not in text_column.TYPE_WORDS | text_column.EMPTY_WORDS]
    return 2 * len(left) >= len(set(texts)) and bool(left) and all(_RULE.fullmatch(text) and not _NO_PURPOSE.fullmatch(text) for text in left)


def supply():
    """Families of each side, the cases they carry under `CAP`, and N: the most columns that share no family at all."""
    known = lexicon()
    shared = sorted(word for word, names in known.items() if len(names) > 1)
    per = {kind: sorted({name[1] for names in known.values() if len(names) == 1 for name in names if name[0] == kind}) for kind in KINDS}
    purposes = per.pop(next(iter(KINDS)))
    clear = [name for name in purposes if _PAID_FOR.search(name) and name not in _TWO]
    asked = [name for name in clear if not by_rule([name])]
    found = {"purposes": purposes, "clear": clear, "clear_and_no_rule": asked, "near_miss": [name for names in per.values() for name in names]}
    return shared, {**{side: {"families": len(names), **{f"columns_of_{width}": {"cases": len(names) * CAP // width, "N": len(names) // width}
                                                        for width in (3, 4, 8)}} for side, names in found.items()},
                    # Words of the other kinds that the rule would call a purpose by themselves.
                    "rule_takes_wrongly": {kind: [name for name in names if by_rule([name])] for kind, names in per.items()}}


def main(argv):
    shared, counts = supply()
    if argv:
        known = lexicon()
        pattern = re.compile("|".join(sorted(map(re.escape, known), key=len, reverse=True)))
        texts = Path(argv[0]).read_text(encoding="utf-8").splitlines()
        sorted_ = [family(text, known, pattern) for text in texts if text.strip()]
        # Counts only: the file may hold texts that must not be printed.
        print(json.dumps({"texts": len(sorted_), "families": len(set(sorted_) - {frozenset()}), "no_list": sorted_.count(frozenset())}))
        return
    print(json.dumps({"in_two_lists": shared, **counts, "needed": {"cases": NEEDED, "N": FAMILIES}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
