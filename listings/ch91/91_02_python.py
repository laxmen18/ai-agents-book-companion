async def collect_rollouts(policy, env_pool, tasks, group_size, max_turns):
    batch = []
    for task in tasks:
        group = await asyncio.gather(*(
            rollout(policy, await env_pool.fresh(task, seed=i), task, max_turns)
            for i in range(group_size)))
        batch.extend(group)
    return batch

async def rollout(policy, env, task, max_turns) -> Trajectory:
    traj = Trajectory(task_id=task.id)
    obs = env.reset()
    traj.add_env_tokens(obs)                       # action_mask = 0
    for _ in range(max_turns):
        out = await policy.generate(traj.context(), record_logprobs=True)
        traj.add_policy_tokens(out)                # action_mask = 1, logp_old kept
        if out.is_final:
            break
        result = env.step(out.tool_call)           # runs in the sandbox
        traj.add_env_tokens(result)                # action_mask = 0
    traj.reward = env.grade()                      # computed outside the sandbox
    env.close()
    return traj
