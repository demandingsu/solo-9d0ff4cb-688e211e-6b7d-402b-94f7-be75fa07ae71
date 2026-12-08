"""换机白平衡实训样卡。

场景：摄影课学生换了机身，需要重新核查白平衡才能交卷。
卡片覆盖：
  * 前置检查（c8 机身识别通过后才能进入设置）；
  * 作废旧检查（换回旧机身 => 之前的白平衡结果作废）；
  * 一个故意的漏检分支（s1 直接交卷，绕过必检项），
    用来演示核查器如何发现"能漏检交卷"并给出复走路线。
"""

SAMPLE_CARD = {
    "title": "换机白平衡核查实训卡",
    "description": (
        "学生更换相机机身后，重新完成白平衡核查。"
        "老师指定 c1~c5 为交卷时必须有效的检查；"
        "若换回旧机身，新机身的检查结果全部作废。"
    ),
    "checks": [
        {"id": "c1", "label": "机身编号已登记", "required": True},
        {"id": "c2", "label": "镜头与卡口匹配", "required": True},
        {"id": "c3", "label": "白平衡模式与光源匹配", "required": True},
        {"id": "c4", "label": "灰卡自定义白平衡通过", "required": True},
        {"id": "c5", "label": "试拍样片无色偏", "required": True},
        {"id": "c6", "label": "自动白平衡结果已留档", "required": False},
        {"id": "c7", "label": "已重新配对镜头", "required": False},
        {"id": "c8", "label": "机身识别（新/旧机身）", "required": False},
    ],
    "start": "s1",
    "steps": [
        {
            "id": "s1",
            "title": "第 1 步：拿到换上来的相机",
            "body": "先识别这台机身是新机身还是原来的旧机身。",
            "options": [
                {
                    "id": "o1a",
                    "label": "确认是新机身，登记机身编号",
                    "goto": "s2",
                    "requires": [],
                    "records": ["c1", "c8"],
                    "invalidates": [],
                    "submit": False,
                },
                {
                    "id": "o1b",
                    "label": "是旧机身，直接交卷（跳过白平衡）",
                    "goto": None,
                    "requires": [],
                    "records": [],
                    "invalidates": [],
                    "submit": True,
                },
            ],
        },
        {
            "id": "s2",
            "title": "第 2 步：检查镜头与卡口",
            "body": "换机后确认镜头卡口匹配，必要时重新配对。",
            "options": [
                {
                    "id": "o2a",
                    "label": "卡口匹配，检查通过",
                    "goto": "s3",
                    "requires": ["c1"],
                    "records": ["c2"],
                    "invalidates": [],
                    "submit": False,
                },
                {
                    "id": "o2b",
                    "label": "重新配对镜头后通过",
                    "goto": "s3",
                    "requires": ["c1"],
                    "records": ["c2", "c7"],
                    "invalidates": [],
                    "submit": False,
                },
                {
                    "id": "o2c",
                    "label": "发现拿错机身，换回旧机身",
                    "goto": "s1",
                    "requires": [],
                    "records": [],
                    "invalidates": ["c1", "c2", "c3", "c4", "c5", "c8"],
                    "submit": False,
                },
            ],
        },
        {
            "id": "s3",
            "title": "第 3 步：设置白平衡模式",
            "body": "根据现场光源选择白平衡模式；自动白平衡需留档。",
            "options": [
                {
                    "id": "o3a",
                    "label": "按光源选择对应模式（日光/阴影/钨丝灯）",
                    "goto": "s4",
                    "requires": ["c2"],
                    "records": ["c3"],
                    "invalidates": [],
                    "submit": False,
                },
                {
                    "id": "o3b",
                    "label": "先用自动白平衡并留档",
                    "goto": "s4",
                    "requires": ["c2"],
                    "records": ["c3", "c6"],
                    "invalidates": [],
                    "submit": False,
                },
            ],
        },
        {
            "id": "s4",
            "title": "第 4 步：灰卡自定义白平衡",
            "body": "对灰卡拍摄并完成自定义白平衡校准。",
            "options": [
                {
                    "id": "o4a",
                    "label": "灰卡校准通过",
                    "goto": "s5",
                    "requires": ["c3"],
                    "records": ["c4"],
                    "invalidates": [],
                    "submit": False,
                },
                {
                    "id": "o4b",
                    "label": "光源变了，回第 3 步重选模式",
                    "goto": "s3",
                    "requires": [],
                    "records": [],
                    "invalidates": ["c4"],
                    "submit": False,
                },
            ],
        },
        {
            "id": "s5",
            "title": "第 5 步：试拍并交卷",
            "body": "试拍一张样片确认无色偏，然后交卷。",
            "options": [
                {
                    "id": "o5a",
                    "label": "试拍无色偏，交卷",
                    "goto": None,
                    "requires": ["c4"],
                    "records": ["c5"],
                    "invalidates": [],
                    "submit": True,
                },
                {
                    "id": "o5b",
                    "label": "样片仍有色偏，回第 4 步重校",
                    "goto": "s4",
                    "requires": [],
                    "records": [],
                    "invalidates": ["c5"],
                    "submit": False,
                },
            ],
        },
    ],
}
