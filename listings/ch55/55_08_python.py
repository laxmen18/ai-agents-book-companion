def annotate(screenshot: Image, obs: Observation) -> Image:
    for node in obs.interactive_nodes():
        draw_box(screenshot, node.rect, colour=colour_for(node.role))
        draw_label(screenshot, node.rect.top_left, str(node.id),
                   background=colour_for(node.role))
    return screenshot
