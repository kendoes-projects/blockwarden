"""Minecraft 1.12 and older: block numbers and the names from before the 1.13 renaming.

Worked out from PrismarineJS/minecraft-data (MIT). "wool:14=red_wool" means wool with data value 14.
"""


def _table(text):
    return dict(p.split("=", 1) for p in text.split())


# position = block number
BLOCKS = """
    air stone grass dirt cobblestone planks sapling bedrock flowing_water water flowing_lava lava sand gravel gold_ore iron_ore coal_ore log leaves
    sponge glass lapis_ore lapis_block dispenser sandstone noteblock bed golden_rail detector_rail sticky_piston web tallgrass deadbush piston
    piston_head wool piston_extension yellow_flower red_flower brown_mushroom red_mushroom gold_block iron_block double_stone_slab stone_slab
    brick_block tnt bookshelf mossy_cobblestone obsidian torch fire mob_spawner oak_stairs chest redstone_wire diamond_ore diamond_block
    crafting_table wheat farmland furnace lit_furnace standing_sign wooden_door ladder rail stone_stairs wall_sign lever stone_pressure_plate
    iron_door wooden_pressure_plate redstone_ore lit_redstone_ore unlit_redstone_torch redstone_torch stone_button snow_layer ice snow cactus clay
    reeds jukebox fence pumpkin netherrack soul_sand glowstone portal lit_pumpkin cake unpowered_repeater powered_repeater stained_glass trapdoor
    monster_egg stonebrick brown_mushroom_block red_mushroom_block iron_bars glass_pane melon_block pumpkin_stem melon_stem vine fence_gate
    brick_stairs stone_brick_stairs mycelium waterlily nether_brick nether_brick_fence nether_brick_stairs nether_wart enchanting_table brewing_stand
    cauldron end_portal end_portal_frame end_stone dragon_egg redstone_lamp lit_redstone_lamp double_wooden_slab wooden_slab cocoa sandstone_stairs
    emerald_ore ender_chest tripwire_hook tripwire emerald_block spruce_stairs birch_stairs jungle_stairs command_block beacon cobblestone_wall
    flower_pot carrots potatoes wooden_button skull anvil trapped_chest light_weighted_pressure_plate heavy_weighted_pressure_plate
    unpowered_comparator powered_comparator daylight_detector redstone_block quartz_ore hopper quartz_block quartz_stairs activator_rail dropper
    stained_hardened_clay stained_glass_pane leaves2 log2 acacia_stairs dark_oak_stairs slime barrier iron_trapdoor prismarine sea_lantern hay_block
    carpet hardened_clay coal_block packed_ice double_plant standing_banner wall_banner daylight_detector_inverted red_sandstone red_sandstone_stairs
    double_stone_slab2 stone_slab2 spruce_fence_gate birch_fence_gate jungle_fence_gate dark_oak_fence_gate acacia_fence_gate spruce_fence birch_fence
    jungle_fence dark_oak_fence acacia_fence spruce_door birch_door jungle_door acacia_door dark_oak_door end_rod chorus_plant chorus_flower
    purpur_block purpur_pillar purpur_stairs purpur_double_slab purpur_slab end_bricks beetroots grass_path end_gateway repeating_command_block
    chain_command_block frosted_ice magma nether_wart_block red_nether_brick bone_block structure_void observer white_shulker_box orange_shulker_box
    magenta_shulker_box light_blue_shulker_box yellow_shulker_box lime_shulker_box pink_shulker_box gray_shulker_box light_gray_shulker_box
    cyan_shulker_box purple_shulker_box blue_shulker_box brown_shulker_box green_shulker_box red_shulker_box black_shulker_box white_glazed_terracotta
    orange_glazed_terracotta magenta_glazed_terracotta light_blue_glazed_terracotta yellow_glazed_terracotta lime_glazed_terracotta
    pink_glazed_terracotta gray_glazed_terracotta light_gray_glazed_terracotta cyan_glazed_terracotta purple_glazed_terracotta blue_glazed_terracotta
    brown_glazed_terracotta green_glazed_terracotta red_glazed_terracotta black_glazed_terracotta concrete concrete_powder air air structure_block
""".split()

BLOCK_NAMES = _table("""
    stone:1=granite stone:2=polished_granite stone:3=diorite stone:4=polished_diorite stone:5=andesite stone:6=polished_andesite grass=grass_block
    dirt:1=coarse_dirt dirt:2=podzol planks=oak_planks planks:1=spruce_planks planks:2=birch_planks planks:3=jungle_planks planks:4=acacia_planks
    planks:5=dark_oak_planks sapling=oak_sapling sapling:1=spruce_sapling sapling:2=birch_sapling sapling:3=jungle_sapling sapling:4=acacia_sapling
    sapling:5=dark_oak_sapling sapling:9=spruce_sapling sapling:10=birch_sapling sapling:11=jungle_sapling sapling:12=acacia_sapling
    sapling:13=dark_oak_sapling flowing_water=water flowing_lava=lava sand:1=red_sand log=oak_log log:1=spruce_log log:2=birch_log log:3=jungle_log
    log:5=spruce_log log:6=birch_log log:7=jungle_log log:9=spruce_log log:10=birch_log log:11=jungle_log log:12=oak_wood log:13=spruce_wood
    log:14=birch_wood log:15=jungle_wood leaves=oak_leaves leaves:1=spruce_leaves leaves:2=birch_leaves leaves:3=jungle_leaves leaves:5=spruce_leaves
    leaves:6=birch_leaves leaves:7=jungle_leaves leaves:9=spruce_leaves leaves:10=birch_leaves leaves:11=jungle_leaves leaves:13=spruce_leaves
    leaves:14=birch_leaves leaves:15=jungle_leaves sponge:1=wet_sponge sandstone:1=chiseled_sandstone sandstone:2=cut_sandstone noteblock=note_block
    bed=red_bed golden_rail=powered_rail web=cobweb tallgrass=dead_bush tallgrass:1=grass tallgrass:2=fern deadbush=dead_bush wool=white_wool
    wool:1=orange_wool wool:2=magenta_wool wool:3=light_blue_wool wool:4=yellow_wool wool:5=lime_wool wool:6=pink_wool wool:7=gray_wool
    wool:8=light_gray_wool wool:9=cyan_wool wool:10=purple_wool wool:11=blue_wool wool:12=brown_wool wool:13=green_wool wool:14=red_wool
    wool:15=black_wool piston_extension=moving_piston yellow_flower=dandelion red_flower=poppy red_flower:1=blue_orchid red_flower:2=allium
    red_flower:3=azure_bluet red_flower:4=red_tulip red_flower:5=orange_tulip red_flower:6=white_tulip red_flower:7=pink_tulip
    red_flower:8=oxeye_daisy double_stone_slab=stone_slab double_stone_slab:1=sandstone_slab double_stone_slab:2=petrified_oak_slab
    double_stone_slab:3=cobblestone_slab double_stone_slab:4=brick_slab double_stone_slab:5=stone_brick_slab double_stone_slab:6=nether_brick_slab
    double_stone_slab:7=quartz_slab double_stone_slab:8=smooth_stone double_stone_slab:9=smooth_sandstone double_stone_slab:10=petrified_oak_slab
    double_stone_slab:11=cobblestone_slab double_stone_slab:12=brick_slab double_stone_slab:13=stone_brick_slab double_stone_slab:14=nether_brick_slab
    double_stone_slab:15=smooth_quartz stone_slab:1=sandstone_slab stone_slab:2=petrified_oak_slab stone_slab:3=cobblestone_slab
    stone_slab:4=brick_slab stone_slab:5=stone_brick_slab stone_slab:6=nether_brick_slab stone_slab:7=quartz_slab stone_slab:9=sandstone_slab
    stone_slab:10=petrified_oak_slab stone_slab:11=cobblestone_slab stone_slab:12=brick_slab stone_slab:13=stone_brick_slab
    stone_slab:14=nether_brick_slab stone_slab:15=quartz_slab brick_block=bricks torch:1=wall_torch torch:2=wall_torch torch:3=wall_torch
    torch:4=wall_torch mob_spawner=spawner lit_furnace:2=furnace lit_furnace:3=furnace lit_furnace:4=furnace lit_furnace:5=furnace
    standing_sign=oak_sign wooden_door=oak_door stone_stairs=cobblestone_stairs wooden_pressure_plate=oak_pressure_plate lit_redstone_ore=redstone_ore
    unlit_redstone_torch:1=redstone_wall_torch unlit_redstone_torch:2=redstone_wall_torch unlit_redstone_torch:3=redstone_wall_torch
    unlit_redstone_torch:4=redstone_wall_torch unlit_redstone_torch:5=redstone_torch redstone_torch:1=redstone_wall_torch
    redstone_torch:2=redstone_wall_torch redstone_torch:3=redstone_wall_torch redstone_torch:4=redstone_wall_torch snow_layer=snow snow=snow_block
    reeds=sugar_cane fence=oak_fence pumpkin=carved_pumpkin portal:1=nether_portal portal:2=nether_portal lit_pumpkin=jack_o_lantern
    unpowered_repeater=repeater powered_repeater=repeater stained_glass=white_stained_glass stained_glass:1=orange_stained_glass
    stained_glass:2=magenta_stained_glass stained_glass:3=light_blue_stained_glass stained_glass:4=yellow_stained_glass
    stained_glass:5=lime_stained_glass stained_glass:6=pink_stained_glass stained_glass:7=gray_stained_glass stained_glass:8=light_gray_stained_glass
    stained_glass:9=cyan_stained_glass stained_glass:10=purple_stained_glass stained_glass:11=blue_stained_glass stained_glass:12=brown_stained_glass
    stained_glass:13=green_stained_glass stained_glass:14=red_stained_glass stained_glass:15=black_stained_glass trapdoor=oak_trapdoor
    monster_egg=infested_stone monster_egg:1=infested_cobblestone monster_egg:2=infested_stone_bricks monster_egg:3=infested_mossy_stone_bricks
    monster_egg:4=infested_cracked_stone_bricks monster_egg:5=infested_chiseled_stone_bricks stonebrick=stone_bricks stonebrick:1=mossy_stone_bricks
    stonebrick:2=cracked_stone_bricks stonebrick:3=chiseled_stone_bricks brown_mushroom_block:10=mushroom_stem brown_mushroom_block:15=mushroom_stem
    red_mushroom_block:10=mushroom_stem red_mushroom_block:15=mushroom_stem melon_block=melon fence_gate=oak_fence_gate waterlily=lily_pad
    nether_brick=nether_bricks lit_redstone_lamp=redstone_lamp double_wooden_slab=oak_slab double_wooden_slab:1=spruce_slab
    double_wooden_slab:2=birch_slab double_wooden_slab:3=jungle_slab double_wooden_slab:4=acacia_slab double_wooden_slab:5=dark_oak_slab
    wooden_slab=oak_slab wooden_slab:1=spruce_slab wooden_slab:2=birch_slab wooden_slab:3=jungle_slab wooden_slab:4=acacia_slab
    wooden_slab:5=dark_oak_slab wooden_slab:9=spruce_slab wooden_slab:10=birch_slab wooden_slab:11=jungle_slab wooden_slab:12=acacia_slab
    wooden_slab:13=dark_oak_slab cobblestone_wall:1=mossy_cobblestone_wall flower_pot:1=potted_poppy flower_pot:2=potted_dandelion
    flower_pot:3=potted_oak_sapling flower_pot:4=potted_spruce_sapling flower_pot:5=potted_birch_sapling flower_pot:6=potted_jungle_sapling
    flower_pot:7=potted_red_mushroom flower_pot:8=potted_brown_mushroom flower_pot:9=potted_cactus flower_pot:10=potted_dead_bush
    flower_pot:11=potted_fern flower_pot:12=potted_acacia_sapling flower_pot:13=potted_dark_oak_sapling flower_pot:14=potted_blue_orchid
    flower_pot:15=potted_allium wooden_button=oak_button skull=skeleton_skull skull:2=skeleton_wall_skull skull:3=skeleton_wall_skull
    skull:4=skeleton_wall_skull skull:5=skeleton_wall_skull skull:10=skeleton_wall_skull skull:11=skeleton_wall_skull skull:12=skeleton_wall_skull
    skull:13=skeleton_wall_skull anvil:4=chipped_anvil anvil:5=chipped_anvil anvil:6=chipped_anvil anvil:7=chipped_anvil anvil:8=damaged_anvil
    anvil:9=damaged_anvil anvil:10=damaged_anvil anvil:11=damaged_anvil unpowered_comparator=comparator powered_comparator=comparator
    quartz_ore=nether_quartz_ore quartz_block:1=chiseled_quartz_block quartz_block:2=quartz_pillar quartz_block:3=quartz_pillar
    quartz_block:4=quartz_pillar quartz_block:6=quartz_pillar quartz_block:10=quartz_pillar stained_hardened_clay=white_terracotta
    stained_hardened_clay:1=orange_terracotta stained_hardened_clay:2=magenta_terracotta stained_hardened_clay:3=light_blue_terracotta
    stained_hardened_clay:4=yellow_terracotta stained_hardened_clay:5=lime_terracotta stained_hardened_clay:6=pink_terracotta
    stained_hardened_clay:7=gray_terracotta stained_hardened_clay:8=light_gray_terracotta stained_hardened_clay:9=cyan_terracotta
    stained_hardened_clay:10=purple_terracotta stained_hardened_clay:11=blue_terracotta stained_hardened_clay:12=brown_terracotta
    stained_hardened_clay:13=green_terracotta stained_hardened_clay:14=red_terracotta stained_hardened_clay:15=black_terracotta
    stained_glass_pane=white_stained_glass_pane stained_glass_pane:1=orange_stained_glass_pane stained_glass_pane:2=magenta_stained_glass_pane
    stained_glass_pane:3=light_blue_stained_glass_pane stained_glass_pane:4=yellow_stained_glass_pane stained_glass_pane:5=lime_stained_glass_pane
    stained_glass_pane:6=pink_stained_glass_pane stained_glass_pane:7=gray_stained_glass_pane stained_glass_pane:8=light_gray_stained_glass_pane
    stained_glass_pane:9=cyan_stained_glass_pane stained_glass_pane:10=purple_stained_glass_pane stained_glass_pane:11=blue_stained_glass_pane
    stained_glass_pane:12=brown_stained_glass_pane stained_glass_pane:13=green_stained_glass_pane stained_glass_pane:14=red_stained_glass_pane
    stained_glass_pane:15=black_stained_glass_pane leaves2=acacia_leaves leaves2:1=dark_oak_leaves leaves2:5=dark_oak_leaves leaves2:9=dark_oak_leaves
    leaves2:13=dark_oak_leaves log2=acacia_log log2:1=dark_oak_log log2:5=dark_oak_log log2:9=dark_oak_log log2:12=acacia_wood log2:13=dark_oak_wood
    slime=slime_block prismarine:1=prismarine_bricks prismarine:2=dark_prismarine carpet=white_carpet carpet:1=orange_carpet carpet:2=magenta_carpet
    carpet:3=light_blue_carpet carpet:4=yellow_carpet carpet:5=lime_carpet carpet:6=pink_carpet carpet:7=gray_carpet carpet:8=light_gray_carpet
    carpet:9=cyan_carpet carpet:10=purple_carpet carpet:11=blue_carpet carpet:12=brown_carpet carpet:13=green_carpet carpet:14=red_carpet
    carpet:15=black_carpet hardened_clay=terracotta double_plant=sunflower double_plant:1=lilac double_plant:2=tall_grass double_plant:3=large_fern
    double_plant:4=rose_bush double_plant:5=peony double_plant:9=lilac double_plant:10=tall_grass double_plant:11=large_fern double_plant:12=rose_bush
    double_plant:13=peony standing_banner=white_banner wall_banner:2=white_wall_banner wall_banner:3=white_wall_banner wall_banner:4=white_wall_banner
    wall_banner:5=white_wall_banner daylight_detector_inverted=daylight_detector red_sandstone:1=chiseled_red_sandstone
    red_sandstone:2=cut_red_sandstone double_stone_slab2=red_sandstone_slab double_stone_slab2:8=smooth_red_sandstone stone_slab2=red_sandstone_slab
    purpur_double_slab=purpur_slab end_bricks=end_stone_bricks magma=magma_block red_nether_brick=red_nether_bricks concrete=white_concrete
    concrete:1=orange_concrete concrete:2=magenta_concrete concrete:3=light_blue_concrete concrete:4=yellow_concrete concrete:5=lime_concrete
    concrete:6=pink_concrete concrete:7=gray_concrete concrete:8=light_gray_concrete concrete:9=cyan_concrete concrete:10=purple_concrete
    concrete:11=blue_concrete concrete:12=brown_concrete concrete:13=green_concrete concrete:14=red_concrete concrete:15=black_concrete
    concrete_powder=white_concrete_powder concrete_powder:1=orange_concrete_powder concrete_powder:2=magenta_concrete_powder
    concrete_powder:3=light_blue_concrete_powder concrete_powder:4=yellow_concrete_powder concrete_powder:5=lime_concrete_powder
    concrete_powder:6=pink_concrete_powder concrete_powder:7=gray_concrete_powder concrete_powder:8=light_gray_concrete_powder
    concrete_powder:9=cyan_concrete_powder concrete_powder:10=purple_concrete_powder concrete_powder:11=blue_concrete_powder
    concrete_powder:12=brown_concrete_powder concrete_powder:13=green_concrete_powder concrete_powder:14=red_concrete_powder
    concrete_powder:15=black_concrete_powder
""")

# items whose new name differs from the block with the same name
ITEM_NAMES = _table("""
    anvil:1=chipped_anvil anvil:2=damaged_anvil silver_shulker_box=light_gray_shulker_box silver_glazed_terracotta=light_gray_glazed_terracotta
    coal:1=charcoal golden_apple:1=enchanted_golden_apple boat=oak_boat fish=cod fish:1=salmon fish:2=tropical_fish fish:3=pufferfish
    cooked_fish=cooked_cod cooked_fish:1=cooked_salmon dye=ink_sac dye:1=red_dye dye:2=green_dye dye:3=cocoa_beans dye:4=lapis_lazuli dye:5=purple_dye
    dye:6=cyan_dye dye:7=light_gray_dye dye:8=gray_dye dye:9=pink_dye dye:10=lime_dye dye:11=yellow_dye dye:12=light_blue_dye dye:13=magenta_dye
    dye:14=orange_dye dye:15=bone_meal bed=white_bed bed:1=orange_bed bed:2=magenta_bed bed:3=light_blue_bed bed:4=yellow_bed bed:5=lime_bed
    bed:6=pink_bed bed:7=gray_bed bed:8=light_gray_bed bed:9=cyan_bed bed:10=purple_bed bed:11=blue_bed bed:12=brown_bed bed:13=green_bed
    bed:14=red_bed bed:15=black_bed melon=melon_slice speckled_melon=glistering_melon_slice spawn_egg=pig_spawn_egg skull:1=wither_skeleton_skull
    skull:2=zombie_head skull:3=player_head skull:4=creeper_head skull:5=dragon_head fireworks=firework_rocket firework_charge=firework_star
    netherbrick=nether_brick banner=black_banner banner:1=red_banner banner:2=green_banner banner:3=brown_banner banner:4=blue_banner
    banner:5=purple_banner banner:6=cyan_banner banner:7=light_gray_banner banner:8=gray_banner banner:9=pink_banner banner:10=lime_banner
    banner:11=yellow_banner banner:12=light_blue_banner banner:13=magenta_banner banner:14=orange_banner banner:15=white_banner
    chorus_fruit_popped=popped_chorus_fruit record_13=music_disc_13 record_cat=music_disc_cat record_blocks=music_disc_blocks
    record_chirp=music_disc_chirp record_far=music_disc_far record_mall=music_disc_mall record_mellohi=music_disc_mellohi record_stal=music_disc_stal
    record_strad=music_disc_strad record_ward=music_disc_ward record_11=music_disc_11 record_wait=music_disc_wait
""")


def modern(name, meta=0, item=False):
    """New name of an old vanilla block or item ("wool", 14 -> "red_wool"). Unknown names stay as they are."""
    for key in (f"{name}:{meta}", name):
        for table in (ITEM_NAMES, BLOCK_NAMES) if item else (BLOCK_NAMES,):
            if key in table:
                return table[key]
    return name


# 1.12 mod items whose kinds are only numbered in the mod's code: number -> its name in the textures and language file.
KINDS = {
    "immersiveengineering:tool": dict(enumerate("hammer wirecutter voltmeter manual".split())),
    "immersiveengineering:material": dict(enumerate("""
        stick_treated stick_iron stick_steel stick_aluminum hemp_fiber hemp_fabric coal_coke slag component_iron component_steel
        waterwheel_segment windmill_blade windmill_sail wooden_grip gunpart_barrel gunpart_drum gunpart_hammer dust_coke dust_hop_graphite
        ingot_hop_graphite wire_copper wire_electrum wire_aluminum wire_steel dust_saltpeter dust_sulfur electron_tube circuit_board
    """.split())),
    "thermalfoundation:material": {int(k): v for k, v in _table("""
        0=dustiron 1=dustgold 2=dustdiamond 16=nuggetdiamond 17=nuggetemerald 22=gearwood 23=gearstone 24=geariron 25=geargold 26=geardiamond
        27=gearemerald 32=plateiron 33=plategold 64=dustcopper 65=dusttin 66=dustsilver 67=dustlead 68=dustaluminum 69=dustnickel 70=dustplatinum
        71=dustiridium 72=dustmithril 96=duststeel 97=dustelectrum 98=dustinvar 99=dustbronze 100=dustconstantan 101=dustsignalum 102=dustlumium
        103=dustenderium 128=ingotcopper 129=ingottin 130=ingotsilver 131=ingotlead 132=ingotaluminum 133=ingotnickel 134=ingotplatinum
        135=ingotiridium 136=ingotmithril 160=ingotsteel 161=ingotelectrum 162=ingotinvar 163=ingotbronze 164=ingotconstantan 165=ingotsignalum
        166=ingotlumium 167=ingotenderium 192=nuggetcopper 193=nuggettin 194=nuggetsilver 195=nuggetlead 196=nuggetaluminum 197=nuggetnickel
        198=nuggetplatinum 199=nuggetiridium 200=nuggetmithril 224=nuggetsteel 225=nuggetelectrum 226=nuggetinvar 227=nuggetbronze
        228=nuggetconstantan 229=nuggetsignalum 230=nuggetlumium 231=nuggetenderium 256=gearcopper 257=geartin 258=gearsilver 259=gearlead
        260=gearaluminum 261=gearnickel 262=gearplatinum 263=geariridium 264=gearmithril 288=gearsteel 289=gearelectrum 290=gearinvar
        291=gearbronze 292=gearconstantan 293=gearsignalum 294=gearlumium 295=gearenderium 320=platecopper 321=platetin 322=platesilver
        323=platelead 324=platealuminum 325=platenickel 326=plateplatinum 327=plateiridium 328=platemithril 352=platesteel 353=plateelectrum
        354=plateinvar 355=platebronze 356=plateconstantan 357=platesignalum 358=platelumium 359=plateenderium 512=redstoneservo 513=powercoilgold
        514=powercoilsilver 515=powercoilelectrum 640=parttoolcasing 656=partdrillhead 657=partsawblade 768=dustcoal 769=dustcharcoal
        770=dustobsidian 771=dustsulfur 772=dustniter 800=dustwood 801=dustwoodcompressed 802=fuelcoke 816=dustbiomass 817=dustbiomassrich
        818=dustbioblend 819=dustbioblendrich 832=globrosin 833=globtar 864=crystalslag 865=crystalslagrich 866=crystalcinnabar
        892=crystalcrudeoil 893=crystalredstone 894=crystalglowstone 895=crystalender 1024=dustpyrotheum 1025=dustcryotheum 1026=dustaerotheum
        1027=dustpetrotheum 1028=dustmana 2048=rodblizz 2049=dustblizz 2050=rodblitz 2051=dustblitz 2052=rodbasalz 2053=dustbasalz
    """).items()},
}
