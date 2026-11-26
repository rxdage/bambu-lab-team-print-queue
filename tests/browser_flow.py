"""Exercise a disposable, empty workstation started for this test."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from examples.make_sample import make_sample


def run(url, screenshot=None):
    with TemporaryDirectory() as temporary, sync_playwright() as automation:
        sample = Path(temporary) / "cube.3mf"
        make_sample(sample)
        browser = automation.chromium.launch(
            channel=os.getenv("BROWSER_CHANNEL") or None
        )
        try:
            contexts = [
                browser.new_context(viewport={"width": 1280, "height": 860})
                for _ in range(2)
            ]
            member, operator = [context.new_page() for context in contexts]
            errors = []
            for page, name in ((member, "maker"), (operator, "desk")):
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                page.wait_for_load_state("networkidle")
                page.get_by_label("用户名").fill(name)
                page.get_by_label("密码").fill(os.environ["PLATE_TEST_PASSWORD"])
                page.get_by_role("button", name="登录").click()
                expect(page.get_by_role("heading", name="共享打印台")).to_be_visible()
            operator.get_by_text("更新现场配置", exact=True).click()
            operator.get_by_label("板材、喷嘴、料位和核对时间").fill(
                "纹理 PEI 板 · 0.4 mm 喷嘴 · 白色 PLA（人工核对）"
            )
            operator.get_by_role("button", name="保存配置").click()

            def submit(page, name):
                page.get_by_label("工单名称").fill(name)
                page.get_by_label("本盘要求").fill(
                    "PLA · 0.4 mm · 纹理 PEI 板，开打前核对盘面。"
                )
                page.get_by_label("工程或单盘切片").set_input_files(sample)
                page.get_by_role("button", name="加入队列").click()
                expect(
                    page.get_by_role("heading", name=name, exact=False)
                ).to_be_visible()
                return page.url

            job = submit(member, "立方体尺寸试样")
            next_job = submit(operator, "立方体重复性试样")
            member.get_by_role("checkbox").check()
            member.get_by_role("button", name="接手这一盘").click()
            member.get_by_role("button", name="已在实机开打").click()
            member.get_by_role("button", name="已打印完成").click()
            operator.goto(url)
            expect(operator.get_by_text("待取件清盘 · maker")).to_be_visible()
            if screenshot:
                operator.screenshot(path=screenshot)
            operator.goto(job)
            operator.get_by_label(
                "已取件清盘，并已核对下一盘的设备、喷嘴、板材和耗材。"
            ).check()
            operator.get_by_role("button", name="清盘并接手下一盘").click()
            expect(operator).to_have_url(next_job)
            expect(operator.get_by_role("button", name="已在实机开打")).to_be_visible()
            member.reload()
            member.get_by_label("零件或试样").fill("立方体")
            member.get_by_label("实物结果").fill("演示记录，展示反馈如何回填。")
            member.get_by_label("适用条件").fill("教学示例")
            member.get_by_label("下次做法").fill("记录各面的独立测量结果")
            member.get_by_role("checkbox").check()
            member.get_by_role("button", name="保存反馈").click()
            operator.get_by_role("link", name="共享经验").click()
            expect(operator.get_by_text("记录各面的独立测量结果")).to_be_visible()
            operator.reload()
            expect(operator.get_by_text("教学示例", exact=False)).to_be_visible()
            operator.set_viewport_size({"width": 390, "height": 844})
            operator.goto(url)
            expect(operator.get_by_role("heading", name="共享打印台")).to_be_visible()
            assert operator.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--screenshot")
    args = parser.parse_args()
    run(args.url, args.screenshot)
