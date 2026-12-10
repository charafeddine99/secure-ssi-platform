from app.liveness import Failure, Observation, Pose, Thresholds, check_frame, new_steps, verify_sequence

T = Thresholds()
GOOD = dict(faces=1, face_width_ratio=0.3, brightness=120, sharpness=80)


def obs(yaw=0.0, pitch=0.0, digest=None, **kw):
    values = {**GOOD, **kw}
    return Observation(yaw=yaw, pitch=pitch, digest=digest or f"{yaw}{pitch}{kw}", **values)


def test_steps_start_centre_then_three_distinct_movements_in_varied_order():
    orders = set()
    for _ in range(400):
        steps = new_steps()
        assert steps[0] is Pose.CENTRE and len(steps) == 4 and len(set(steps)) == 4
        orders.add(steps)
    assert len(orders) >= 18  # 24 possible


def test_genuine_sequence_passes():
    steps = (Pose.CENTRE, Pose.TURN_LEFT, Pose.LOOK_DOWN, Pose.TURN_RIGHT)
    assert verify_sequence(steps, [obs(0.02), obs(0.35), obs(0.0, 0.2), obs(-0.3)], T).passed


def test_movements_are_judged_from_the_users_own_centre():
    steps = (Pose.CENTRE, Pose.LOOK_UP, Pose.LOOK_DOWN, Pose.TURN_LEFT)
    # this person's resting pitch is +0.1; up and down are relative to it
    assert verify_sequence(steps, [obs(0.0, 0.1), obs(0.0, -0.05), obs(0.0, 0.25), obs(0.3, 0.1)], T).passed


def test_photo_held_still_fails_on_the_first_movement():
    steps = (Pose.CENTRE, Pose.TURN_RIGHT, Pose.TURN_LEFT, Pose.LOOK_UP)
    verdict = verify_sequence(steps, [obs(0, digest="a"), obs(0, digest="b"), obs(0, digest="c"), obs(0, digest="d")], T)
    assert verdict.failure is Failure.POSE_MISMATCH and verdict.step == 1


def test_recording_in_the_wrong_order_fails():
    steps = (Pose.CENTRE, Pose.TURN_LEFT, Pose.TURN_RIGHT, Pose.LOOK_UP)
    verdict = verify_sequence(steps, [obs(0), obs(-0.4), obs(0.4), obs(0, -0.2)], T)
    assert verdict.failure is Failure.POSE_MISMATCH and verdict.step == 1


def test_the_same_frame_twice_is_refused():
    steps = (Pose.CENTRE, Pose.TURN_LEFT, Pose.TURN_RIGHT, Pose.LOOK_UP)
    same = obs(0.3, digest="x")
    verdict = verify_sequence(steps, [obs(0), same, Observation(**{**same.__dict__}), obs(0, -0.2)], T)
    assert verdict.failure is Failure.REPEATED_FRAME


def test_turned_head_is_not_a_centre_reference():
    steps = (Pose.CENTRE, Pose.TURN_LEFT, Pose.TURN_RIGHT, Pose.LOOK_UP)
    assert verify_sequence(steps, [obs(0.3), obs(0.6), obs(0.0), obs(0.3, -0.2)], T).failure is Failure.POSE_MISMATCH


def test_quality_failures_in_the_order_a_user_can_fix_them():
    assert check_frame(obs(faces=0), T) is Failure.NO_FACE
    assert check_frame(obs(faces=2), T) is Failure.MULTIPLE_FACES
    assert check_frame(obs(face_width_ratio=0.1), T) is Failure.FACE_TOO_SMALL
    assert check_frame(obs(brightness=30), T) is Failure.TOO_DARK
    assert check_frame(obs(brightness=240), T) is Failure.TOO_BRIGHT
    assert check_frame(obs(sharpness=5), T) is Failure.TOO_BLURRY
    assert check_frame(obs(), T) is None


def test_wrong_frame_count_and_malformed_steps_fail():
    assert verify_sequence((Pose.CENTRE, Pose.TURN_LEFT), [obs(0)], T).failure is Failure.WRONG_FRAME_COUNT
    assert verify_sequence((Pose.TURN_LEFT,), [obs(0.4)], T).failure is Failure.WRONG_FRAME_COUNT
